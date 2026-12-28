"""Cooperative cancellation for blocking work owned by one standing worker poll."""

import asyncio
from contextvars import ContextVar
from threading import Event

from sqlalchemy import event

from app.core.errors import DomainError

_stops = ContextVar("standing_poll_stops", default=())


def monitor_cancelled():
    return any(signal.is_set() for signal in _stops.get())


def require_active():
    if monitor_cancelled():
        raise DomainError(
            "DEVELOPMENT_AUTHORITY_LOST", "The standing worker poll was cancelled.", 409
        )


def guard_commit(session):
    """Protect a forward transition, leaving durable recovery and stop independent."""
    signals = _stops.get()
    if not signals:
        return
    require_active()

    def veto(transaction):
        transaction.flush()
        if any(signal.is_set() for signal in signals):
            raise DomainError(
                "DEVELOPMENT_AUTHORITY_LOST", "The standing worker poll was cancelled.", 409
            )

    event.listen(session, "before_commit", veto, once=True)


def owned_task(stop, coroutine):
    """Inherit this poll's stop signal even inside a nested to_thread call."""
    token = _stops.set((*_stops.get(), stop))
    try:
        return asyncio.create_task(coroutine)
    finally:
        _stops.reset(token)


async def run_native(operation, *args, monitor=None):
    """Signal the thread and await its settlement before releasing the poll."""
    stop = Event()
    pending = set()

    def launch(action, *values):
        def checked():
            require_active()
            return action(*values)

        task = owned_task(stop, asyncio.to_thread(checked))
        pending.add(task)
        return task

    try:
        work = launch(operation, *args)
        while monitor is not None and not work.done():
            delay = monitor.renewal_delay()
            if delay > 0:
                await asyncio.wait({work}, timeout=delay)
            elif monitor.grant.record.renewal_number < monitor.grant.record.plan.maximum_renewals:
                renewal = launch(monitor.renew)
                await asyncio.shield(renewal)
                pending.discard(renewal)
            else:
                # The existing finite-grant fences enforce the last deadline.
                break
        return await asyncio.shield(work)
    finally:
        stop.set()
        if pending:
            settled = asyncio.gather(*pending, return_exceptions=True)
            interrupted = False
            while not settled.done():
                try:
                    await asyncio.shield(settled)
                except asyncio.CancelledError:
                    # A repeated cancellation must not abandon a native call either.
                    interrupted = True
            if interrupted:
                raise asyncio.CancelledError

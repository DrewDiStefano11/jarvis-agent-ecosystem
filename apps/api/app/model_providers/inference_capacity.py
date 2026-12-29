"""Shared inference backpressure using existing durable idempotency reservations."""

import asyncio
import math
from contextlib import suppress
from datetime import timedelta
from functools import partial

from sqlalchemy.exc import SQLAlchemyError

from app.model_providers.errors import (
    BudgetExceededError,
    ProviderExecutionDisabledError,
    RequestTimeoutError,
)
from app.model_providers.tool_calls import track_native_dispatch
from app.models.inference_capacity import InferenceCapacityStatus
from app.repositories.process_slots import DurableProcessSlots, SlotAcquisition

COMMAND = "model.inference.capacity"
PREFIX = "model-inference-slot-"


class InferenceCapacity(DurableProcessSlots):
    def __init__(self, sessions, *, maximum=1, resources, wait_seconds=30, clock=None):
        super().__init__(sessions, command=COMMAND, prefix=PREFIX, maximum=maximum, clock=clock)
        if (
            type(wait_seconds) not in (int, float)
            or not math.isfinite(wait_seconds)
            or not 0.01 <= wait_seconds <= 300
        ):
            self._refuse()
        self.resources = resources
        self.wait_seconds = wait_seconds
        self._acquisition_cleanups = set()

    def _refuse(self):
        raise ProviderExecutionDisabledError(
            "Native inference admission is unavailable",
            metadata={"reason": "inference_capacity_unavailable"},
        ) from None

    def snapshot(self):
        try:
            now = self.clock()
            count = self.occupied(now)
            return InferenceCapacityStatus(
                status="waiting" if count >= self.maximum else "available",
                maximumConcurrentRequests=self.maximum,
                occupiedSlots=count,
                observedAt=now,
            )
        except (
            SQLAlchemyError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            ProviderExecutionDisabledError,
        ):
            return InferenceCapacityStatus(maximumConcurrentRequests=self.maximum)

    def abandon_acquisition(self, pending):
        async def cleanup():
            with suppress(ProviderExecutionDisabledError):
                claim = await pending
                if claim is not None:
                    await asyncio.to_thread(self.release, claim)

        # Retain the shielded result even after its waiter was cancelled. This
        # owns only an unused reservation; no provider callback can run here.
        cleanup_task = asyncio.create_task(cleanup())
        self._acquisition_cleanups.add(cleanup_task)
        cleanup_task.add_done_callback(self._acquisition_cleanups.discard)

    async def run(self, operation, *, timeout_seconds, before_dispatch=None):
        self._seconds(timeout_seconds)
        reservation_deadline = self.clock() + timedelta(seconds=self.wait_seconds)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.wait_seconds
        claim = None
        while loop.time() < deadline:
            # Sampling/SQLite never blocks the API event loop; unknown resources
            # cannot turn into capacity or permit provider fallback.
            try:
                async with asyncio.timeout_at(deadline):
                    resources_available = await asyncio.to_thread(self.resources)
            except TimeoutError:
                break
            if loop.time() >= deadline:
                break
            if resources_available is True:
                acquisition = SlotAcquisition(reservation_deadline)
                pending = loop.run_in_executor(
                    None, partial(self.try_acquire, timeout_seconds, acquisition=acquisition)
                )
                try:
                    remaining = max(0.001, deadline - loop.time())
                    claim = await asyncio.wait_for(asyncio.shield(pending), remaining)
                except asyncio.CancelledError:
                    acquisition.cancelled.set()
                    self.abandon_acquisition(pending)
                    raise
                except TimeoutError:
                    acquisition.cancelled.set()
                    pending.add_done_callback(
                        lambda result: result.exception() if not result.cancelled() else None
                    )
                    # The write lock serializes revocation with a concurrent commit.
                    # A queued writer observes cancellation before reserving.
                    await asyncio.to_thread(self.release_abandoned, acquisition)
                    break
                if claim is not None:
                    if loop.time() >= deadline:
                        await asyncio.to_thread(self.release, claim)
                        claim = None
                    break
            await asyncio.sleep(min(0.02, max(0, deadline - loop.time())))
        if claim is None:
            raise BudgetExceededError(
                "Native inference capacity wait exceeded its bound",
                metadata={"reason": "inference_capacity_busy"},
            )
        with track_native_dispatch() as outcome:
            started = False
            try:
                await asyncio.to_thread(self.start, claim, timeout_seconds)
                if before_dispatch is not None:
                    await before_dispatch()
                started = True
                try:
                    response = await asyncio.wait_for(operation(), timeout=timeout_seconds)
                except TimeoutError:
                    raise RequestTimeoutError(
                        "Native inference request exceeded its deadline"
                    ) from None
                await asyncio.to_thread(self.release, claim)
                return response
            except BaseException as error:
                unused = (
                    isinstance(error, Exception)
                    and not isinstance(error, (RequestTimeoutError, TimeoutError))
                    and outcome["native"]
                    and not outcome["transport_entered"]
                )
                # Uninstrumented calls, cancellation and entered transport retain
                # quarantine. Native preflight failures prove no HTTP was sent.
                cleanup = asyncio.create_task(
                    asyncio.to_thread(
                        self.settle if started and not unused else self.release, claim
                    )
                )
                with suppress(ProviderExecutionDisabledError, asyncio.CancelledError):
                    await asyncio.shield(cleanup)
                raise

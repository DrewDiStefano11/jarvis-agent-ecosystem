"""Shared inference backpressure using existing durable idempotency reservations.

No routing/activation authority. Expired live started calls are not reclaimed:
wall time cannot prove a still-running process stopped its physical request.
"""

import asyncio
import math
import os
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from secrets import token_hex
from time import monotonic

import psutil
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from app.db.models import IdempotencyRecordRow, SystemStateRow
from app.model_providers.errors import (
    BudgetExceededError,
    ProviderExecutionDisabledError,
    RequestTimeoutError,
)
from app.model_providers.tool_calls import track_native_dispatch
from app.models.inference_capacity import InferenceCapacityStatus

COMMAND = "model.inference.capacity"
PREFIX = "model-inference-slot-"
GRACE_SECONDS = 5


def refuse():
    raise ProviderExecutionDisabledError(
        "Native inference admission is unavailable",
        metadata={"reason": "inference_capacity_unavailable"},
    ) from None


def aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class InferenceCapacity:
    def __init__(self, sessions, *, maximum=1, resources, wait_seconds=30, clock=None):
        if (
            type(maximum) is not int
            or not 1 <= maximum <= 1024
            or type(wait_seconds) not in (int, float)
            or not math.isfinite(wait_seconds)
            or not 0.01 <= wait_seconds <= 300
        ):
            refuse()
        self.sessions, self.maximum, self.resources = sessions, maximum, resources
        self.wait_seconds, self.clock = wait_seconds, clock or (lambda: datetime.now(UTC))
        self._acquisition_cleanups = set()

    @contextmanager
    def _write(self):
        try:
            with self.sessions() as session:
                if session.bind is None or session.bind.dialect.name != "sqlite":
                    refuse()
                session.execute(text("BEGIN IMMEDIATE"))
                yield session
                session.commit()
        except (SQLAlchemyError, ValueError, TypeError, KeyError, AttributeError):
            refuse()

    def _state(self, session):
        state = session.get(SystemStateRow, 1)
        if state is None or state.emergency_stop:
            refuse()

    def _rows(self, session):
        if session.bind is None or session.bind.dialect.name != "sqlite":
            refuse()
        rows = session.scalars(
            select(IdempotencyRecordRow)
            .where(IdempotencyRecordRow.command_type == COMMAND)
            .limit(1025)
        ).all()
        if len(rows) > 1024:
            refuse()
        for row in rows:
            index = int(row.idempotency_key.removeprefix(PREFIX))
            body = row.response_body
            if (
                row.idempotency_key != PREFIX + str(index)
                or not 0 <= index < 1024
                or row.expiration_at is None
                or row.response_status not in (0, 200, 202)
                or body.get("phase") not in {"reserved", "started", "settled", "released"}
                or body.get("slot") != index
                or len(row.canonical_request_hash) != 64
            ):
                refuse()
            if body["phase"] == "started" and (
                type(body.get("pid")) is not int
                or body["pid"] < 1
                or type(body.get("process_started")) not in (float, int)
                or not math.isfinite(body["process_started"])
            ):
                refuse()
        return rows

    def _held(self, row, now):
        if row.response_status == 200:
            return False
        if aware(row.expiration_at) > now:
            return True
        if row.response_body["phase"] != "started":
            return False
        try:
            return (
                psutil.Process(row.response_body["pid"]).create_time()
                == row.response_body["process_started"]
            )
        except psutil.NoSuchProcess:
            return False
        except psutil.Error:
            return True

    @staticmethod
    def _seconds(seconds):
        if (
            type(seconds) not in (int, float)
            or not math.isfinite(seconds)
            or not 0 < seconds <= 3600
        ):
            refuse()

    def try_acquire(self, seconds):
        self._seconds(seconds)
        now = self.clock()
        with self._write() as session:
            self._state(session)
            rows = self._rows(session)
            if sum(self._held(row, now) for row in rows) >= self.maximum:
                return None
            by_key = {row.idempotency_key: row for row in rows}
            for index in range(self.maximum):
                key = PREFIX + str(index)
                row = by_key.get(key)
                if row is None or not self._held(row, now):
                    if row is None:
                        row = IdempotencyRecordRow(idempotency_key=key, command_type=COMMAND)
                        session.add(row)
                    token = token_hex(32)
                    row.canonical_request_hash = token
                    row.response_status = 0
                    row.response_body = {"phase": "reserved", "slot": index}
                    row.created_at = now
                    row.expiration_at = now + timedelta(seconds=seconds + GRACE_SECONDS)
                    return key, token
        return None

    def _owned(self, session, claim):
        rows = self._rows(session)
        row = next((row for row in rows if row.idempotency_key == claim[0]), None)
        if row is None or row.canonical_request_hash != claim[1] or row.response_status == 200:
            refuse()
        return row

    def start(self, claim, seconds):
        self._seconds(seconds)
        with self._write() as session:
            self._state(session)
            row = self._owned(session, claim)
            if aware(row.expiration_at) <= self.clock() or row.response_body["phase"] != "reserved":
                refuse()
            row.response_body = {
                **row.response_body,
                "phase": "started",
                "pid": os.getpid(),
                "process_started": psutil.Process().create_time(),
            }
            row.expiration_at = self.clock() + timedelta(seconds=seconds + GRACE_SECONDS)

    def release(self, claim):
        with self._write() as session:
            row = self._owned(session, claim)
            row.response_body = {"phase": "released", "slot": row.response_body["slot"]}
            row.response_status, row.expiration_at = 200, self.clock()

    def settle(self, claim):
        with self._write() as session:
            row = self._owned(session, claim)
            row.response_body = {"phase": "settled", "slot": row.response_body["slot"]}
            row.response_status = 202

    def snapshot(self):
        try:
            now = self.clock()
            with self.sessions() as session:
                self._state(session)
                count = sum(self._held(row, now) for row in self._rows(session))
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
        deadline = monotonic() + self.wait_seconds
        claim = None
        while monotonic() < deadline:
            # Sampling/SQLite never blocks the API event loop; unknown resources
            # cannot turn into capacity or permit provider fallback.
            if await asyncio.to_thread(self.resources) is True:
                pending = asyncio.create_task(asyncio.to_thread(self.try_acquire, timeout_seconds))
                try:
                    remaining = max(0.001, deadline - monotonic())
                    claim = await asyncio.wait_for(asyncio.shield(pending), remaining)
                except asyncio.CancelledError:
                    self.abandon_acquisition(pending)
                    raise
                except TimeoutError:
                    self.abandon_acquisition(pending)
                    break
                if claim is not None:
                    if monotonic() >= deadline:
                        await asyncio.to_thread(self.release, claim)
                        claim = None
                    break
            await asyncio.sleep(0.02)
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

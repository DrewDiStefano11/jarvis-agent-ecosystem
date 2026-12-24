"""Durable process-bound capacity reservations using the existing idempotency table."""

import math
import os
import re
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from secrets import token_hex
from threading import Event

import psutil
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError

from app.db.models import IdempotencyRecordRow, SystemStateRow

GRACE_SECONDS = 5


def aware(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


class CapacityUnavailable(Exception):
    pass


class SlotAcquisition:
    """Identity and cancellation for a single bounded reservation attempt."""

    def __init__(self, deadline):
        self.deadline = deadline
        self.token = token_hex(32)
        self.cancelled = Event()


class DurableProcessSlots:
    """A dedicated command namespace owns each stage's bounded capacity."""

    def __init__(self, sessions, *, command, prefix, maximum, clock=None):
        if type(maximum) is not int or not 1 <= maximum <= 1024:
            self._refuse()
        self.sessions = sessions
        self.command = command
        self.prefix = prefix
        self.maximum = maximum
        self.clock = clock or (lambda: datetime.now(UTC))

    def _refuse(self):
        raise CapacityUnavailable from None

    @contextmanager
    def _write(self):
        try:
            with self.sessions() as session:
                if session.bind is None or session.bind.dialect.name != "sqlite":
                    self._refuse()
                session.execute(text("BEGIN IMMEDIATE"))
                yield session
                session.commit()
        except (SQLAlchemyError, psutil.Error, ValueError, TypeError, KeyError, AttributeError):
            self._refuse()

    def _state(self, session):
        from app.routine_deployment import admission_closed

        state = session.get(SystemStateRow, 1)
        if state is None or state.emergency_stop or admission_closed(session):
            self._refuse()

    def _rows(self, session):
        if session.bind is None or session.bind.dialect.name != "sqlite":
            self._refuse()
        rows = session.scalars(
            select(IdempotencyRecordRow)
            .where(IdempotencyRecordRow.command_type == self.command)
            .limit(1025)
        ).all()
        if len(rows) > 1024:
            self._refuse()
        for row in rows:
            index = int(row.idempotency_key.removeprefix(self.prefix))
            body = row.response_body
            if (
                row.idempotency_key != self.prefix + str(index)
                or not 0 <= index < 1024
                or row.expiration_at is None
                or row.response_status not in (0, 200, 202)
                or body.get("phase") not in {"reserved", "started", "settled", "released"}
                or body.get("slot") != index
                or len(row.canonical_request_hash) != 64
                or ("scope" in body and not self._valid_scope(body["scope"]))
            ):
                self._refuse()
            if body["phase"] == "started" and (
                type(body.get("pid")) is not int
                or body["pid"] < 1
                or type(body.get("process_started")) not in (float, int)
                or not math.isfinite(body["process_started"])
            ):
                self._refuse()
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

    def _seconds(self, seconds):
        if (
            type(seconds) not in (int, float)
            or not math.isfinite(seconds)
            or not 0 < seconds <= 3600
        ):
            self._refuse()

    @staticmethod
    def _valid_scope(scope):
        return isinstance(scope, str) and re.fullmatch(r"[0-9a-f]{64}", scope) is not None

    def try_acquire(self, seconds, *, scope=None, acquisition=None):
        self._seconds(seconds)
        if scope is not None and not self._valid_scope(scope):
            self._refuse()
        with self._write() as session:
            self._state(session)
            rows = self._rows(session)
            now = self.clock()
            if acquisition is not None and (
                acquisition.cancelled.is_set() or now >= acquisition.deadline
            ):
                return None
            held = [row for row in rows if self._held(row, now)]
            if len(held) >= self.maximum or (
                scope is not None and any(row.response_body.get("scope") == scope for row in held)
            ):
                return None
            by_key = {row.idempotency_key: row for row in rows}
            for index in range(self.maximum):
                key = self.prefix + str(index)
                row = by_key.get(key)
                if row is None or not self._held(row, now):
                    if row is None:
                        row = IdempotencyRecordRow(idempotency_key=key, command_type=self.command)
                        session.add(row)
                    token = acquisition.token if acquisition is not None else token_hex(32)
                    row.canonical_request_hash = token
                    row.response_status = 0
                    row.response_body = {"phase": "reserved", "slot": index}
                    if scope is not None:
                        row.response_body = {**row.response_body, "scope": scope}
                    row.created_at = now
                    expiration = now + timedelta(seconds=seconds + GRACE_SECONDS)
                    if acquisition is not None:
                        expiration = min(expiration, acquisition.deadline)
                    row.expiration_at = expiration
                    return key, token
        return None

    def _owned(self, session, claim):
        rows = self._rows(session)
        row = next((row for row in rows if row.idempotency_key == claim[0]), None)
        if row is None or row.canonical_request_hash != claim[1] or row.response_status == 200:
            self._refuse()
        return row

    def start(self, claim, seconds):
        self._seconds(seconds)
        with self._write() as session:
            self._state(session)
            row = self._owned(session, claim)
            if aware(row.expiration_at) <= self.clock() or row.response_body["phase"] != "reserved":
                self._refuse()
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
            self._release_in_session(row)

    def release_abandoned(self, acquisition):
        """Release only the reservation made by the abandoned admission attempt."""
        with self._write() as session:
            for row in self._rows(session):
                if (
                    row.canonical_request_hash == acquisition.token
                    and row.response_body["phase"] == "reserved"
                ):
                    self._release_in_session(row)
                    return

    def release_settled(self, claim):
        """Reconcile a finished operation after a failed or ambiguous release commit."""
        with self._write() as session:
            row = next(
                (item for item in self._rows(session) if item.idempotency_key == claim[0]), None
            )
            if (
                row is not None
                and row.canonical_request_hash == claim[1]
                and row.response_status != 200
            ):
                self._release_in_session(row)

    def _release_in_session(self, row):
        row.response_body = {"phase": "released", "slot": row.response_body["slot"]}
        row.response_status, row.expiration_at = 200, self.clock()

    def settle(self, claim):
        with self._write() as session:
            row = self._owned(session, claim)
            row.response_body = {"phase": "settled", "slot": row.response_body["slot"]}
            row.response_status = 202

    def occupied_in_session(self, session, now):
        return sum(self._held(row, now) for row in self._rows(session))

    def occupied(self, now):
        with self.sessions() as session:
            self._state(session)
            return self.occupied_in_session(session, now)

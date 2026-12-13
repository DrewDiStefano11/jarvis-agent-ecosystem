from __future__ import annotations

import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.db.models import OutboxEventRow
from app.main import create_app
from tests.test_persistence import database_url


def envelope(event_id: str, session: str | None, sequence: int) -> dict[str, object]:
    return {
        "eventId": event_id,
        "schemaVersion": "1.0",
        "eventType": "agent_runtime.test",
        "timestamp": "2026-01-01T00:00:00Z",
        "sequenceNumber": sequence,
        "eventSessionId": session,
        "correlationId": "corr",
        "source": "agent_runtime",
        "payload": {},
    }


def add_outbox(
    app,
    event_id: str,
    session: str | None,
    sequence: int,
    *,
    created_at: datetime,
    status: str = "pending",
    attempts: int = 0,
) -> None:
    with app.state.repository.session_factory() as db, db.begin():
        db.add(
            OutboxEventRow(
                id=event_id,
                event_type="agent_runtime.test",
                envelope=envelope(event_id, session, sequence),
                correlation_id="corr",
                event_session_id=session,
                sequence_number=sequence,
                status=status,
                created_at=created_at,
                published_at=None,
                publish_attempt_count=attempts,
                last_publish_error=None,
            )
        )


def outbox_statuses(app) -> dict[str, tuple[str, int]]:
    with app.state.repository.session_factory() as db:
        return {
            row.id: (row.status, row.publish_attempt_count)
            for row in db.scalars(
                select(OutboxEventRow).where(OutboxEventRow.event_type == "agent_runtime.test")
            )
        }


def test_dispatcher_restarts_on_a_fresh_event_loop_without_replaying_outbox(tmp_path):
    app = create_app(database_url=database_url(tmp_path / "dispatcher-restart.db"))
    broker = app.state.broker
    seen = []

    async def run_cycle(event_id, sequence):
        entered = asyncio.Event()
        release = asyncio.Event()
        publish = broker._publish_unlocked

        async def controlled(event, outbox_id=None):
            if event.eventId == event_id:
                seen.append(event.eventId)
                entered.set()
                await release.wait()
            await publish(event, outbox_id)

        broker._publish_unlocked = controlled
        add_outbox(app, event_id, "runtime-restart", sequence, created_at=datetime.now(UTC))
        await broker.start_dispatcher(10_000)
        await asyncio.wait_for(entered.wait(), 2)
        contender = asyncio.create_task(broker.dispatch_pending())
        await asyncio.sleep(0)
        release.set()
        try:
            await contender
            await asyncio.sleep(0)
        finally:
            await broker.stop_dispatcher()
            broker._publish_unlocked = publish

    try:
        asyncio.run(run_cycle("before-restart", 1))
        asyncio.run(run_cycle("after-restart", 2))
        assert seen == ["before-restart", "after-restart"]
        assert outbox_statuses(app) == {
            "before-restart": ("published", 1),
            "after-restart": ("published", 1),
        }
        assert not broker.dispatcher_running
    finally:
        app.state.engine.dispose()


@pytest.mark.asyncio
async def test_dispatcher_recovers_from_busy_outbox_acknowledgement(tmp_path, monkeypatch):
    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "busy-outbox.db"))
    repo = app.state.repository
    broker = app.state.broker
    add_outbox(app, "busy-event", "runtime-a", 1, created_at=datetime.now(UTC))
    mark = repo.mark_outbox
    done = asyncio.Event()
    attempts = []

    def mark_with_contention(event_id, published, error=None):
        if event_id == "busy-event":
            attempts.append(published)
            if len(attempts) == 1:
                busy = sqlite3.OperationalError("database is locked")
                busy.sqlite_errorcode = sqlite3.SQLITE_BUSY
                raise OperationalError("UPDATE outbox_events", {}, busy)
            assert outbox_statuses(app)[event_id] == ("pending", 0)
        mark(event_id, published, error)
        if event_id == "busy-event":
            done.set()

    monkeypatch.setattr(repo, "mark_outbox", mark_with_contention)
    await broker.start_dispatcher(1)
    try:
        await asyncio.wait_for(done.wait(), timeout=2)
    finally:
        await broker.stop_dispatcher()

    assert attempts == [True, True]
    assert outbox_statuses(app)["busy-event"] == ("published", 1)
    mark("busy-event", False, "stale duplicate acknowledgement")
    assert outbox_statuses(app)["busy-event"] == ("published", 1)


@pytest.mark.asyncio
@pytest.mark.parametrize("error_code", [sqlite3.SQLITE_BUSY, sqlite3.SQLITE_IOERR])
async def test_explicit_dispatch_keeps_pending_order_when_acknowledgement_fails(
    tmp_path, monkeypatch, error_code
):
    app = create_app(database_url=database_url(tmp_path / "explicit-outbox-ack.db"))
    repo = app.state.repository
    broker = app.state.broker
    now = datetime.now(UTC)
    add_outbox(app, "head", "runtime-a", 1, created_at=now)
    add_outbox(app, "next", "runtime-a", 2, created_at=now)
    marked = []
    mark = repo.mark_outbox

    def mark_first_with_error(event_id, published, error=None):
        marked.append((event_id, published))
        if len(marked) == 1:
            cause = sqlite3.OperationalError("controlled SQLite failure")
            cause.sqlite_errorcode = error_code
            raise OperationalError("UPDATE outbox_events", {}, cause)
        mark(event_id, published, error)

    monkeypatch.setattr(repo, "mark_outbox", mark_first_with_error)
    try:
        if error_code == sqlite3.SQLITE_BUSY:
            await broker.dispatch_pending()
        else:
            with pytest.raises(OperationalError):
                await broker.dispatch_pending()
        assert marked == [("head", True)]
        assert outbox_statuses(app) == {"head": ("pending", 0), "next": ("pending", 0)}
        await broker.dispatch_pending()
        assert marked == [("head", True), ("head", True), ("next", True)]
        assert outbox_statuses(app) == {"head": ("published", 1), "next": ("published", 1)}
    finally:
        app.state.engine.dispose()


def test_pending_outbox_records_order_by_session_sequence_and_id(tmp_path) -> None:
    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "outbox-order.db"))
    same = datetime(2026, 1, 1, tzinfo=UTC)
    add_outbox(app, "z-seq-3", "runtime-a", 3, created_at=same)
    add_outbox(app, "a-seq-1", "runtime-a", 1, created_at=same)
    add_outbox(app, "m-seq-2", "runtime-a", 2, created_at=same)
    add_outbox(app, "legacy", "legacy", 1, created_at=same)
    ids = [
        item[0]
        for item in app.state.repository.pending_outbox_records()
        if item[0] in {"z-seq-3", "a-seq-1", "m-seq-2", "legacy"}
    ]
    assert ids == ["legacy", "a-seq-1"]
    app.state.repository.mark_outbox("a-seq-1", True)
    second_ids = [
        item[0]
        for item in app.state.repository.pending_outbox_records()
        if item[0] in {"z-seq-3", "m-seq-2"}
    ]
    assert second_ids == ["m-seq-2"]


@pytest.mark.asyncio
async def test_immediate_publish_skips_a_row_already_acknowledged_by_polling(tmp_path):
    app = create_app(database_url=database_url(tmp_path / "outbox-interval.db"))
    broker = app.state.broker
    received = []

    class Client:
        async def send_json(self, payload):
            if payload["eventType"] == "system.dispatch.poll-first":
                received.append(payload["eventId"])

    broker.clients.add(Client())
    try:
        async with broker._dispatch_lock:
            polling = asyncio.create_task(broker.dispatch_pending())
            await asyncio.sleep(0)
            immediate = asyncio.create_task(broker.emit("system.dispatch.poll-first", {}))
            await asyncio.sleep(0)
        _, event = await asyncio.gather(polling, immediate)
        assert received == [event.eventId]
        with app.state.repository.session_factory() as session:
            row = session.get(OutboxEventRow, event.eventId)
            assert (row.status, row.publish_attempt_count) == ("published", 1)
    finally:
        app.state.engine.dispose()


@pytest.mark.asyncio
async def test_dispatch_blocks_failed_session_but_not_other_sessions(tmp_path) -> None:
    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "outbox-dispatch.db"))
    same = datetime(2026, 1, 1, tzinfo=UTC)
    add_outbox(app, "a-1", "runtime-a", 1, created_at=same)
    add_outbox(app, "a-2", "runtime-a", 2, created_at=same + timedelta(microseconds=1))
    add_outbox(app, "b-1", "runtime-b", 1, created_at=same + timedelta(microseconds=2))
    published: list[str] = []

    async def publish(event, outbox_id=None):
        if outbox_id == "a-1":
            raise RuntimeError("controlled failure")
        published.append(outbox_id)
        app.state.repository.mark_outbox(outbox_id or event.eventId, True)

    app.state.broker._publish_unlocked = publish
    await app.state.broker.dispatch_pending()
    assert published == ["b-1"]
    assert outbox_statuses(app)["a-1"] == ("failed", 1)
    assert outbox_statuses(app)["a-2"] == ("pending", 0)
    published.clear()

    async def publish_retry(event, outbox_id=None):
        published.append(outbox_id)
        app.state.repository.mark_outbox(outbox_id or event.eventId, True)

    app.state.broker._publish_unlocked = publish_retry
    await app.state.broker.dispatch_pending()
    assert published == ["a-1", "a-2"]


@pytest.mark.asyncio
async def test_exhausted_lower_sequence_blocks_same_session(tmp_path) -> None:
    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "outbox-exhausted.db"))
    same = datetime(2026, 1, 1, tzinfo=UTC)
    add_outbox(
        app,
        "a-1",
        "runtime-a",
        1,
        created_at=same,
        status="failed",
        attempts=app.state.repository.outbox_max_attempts,
    )
    add_outbox(app, "a-2", "runtime-a", 2, created_at=same + timedelta(microseconds=1))
    add_outbox(app, "b-1", "runtime-b", 1, created_at=same + timedelta(microseconds=2))
    published: list[str] = []

    async def publish(event, outbox_id=None):
        published.append(outbox_id)
        app.state.repository.mark_outbox(outbox_id or event.eventId, True)

    app.state.broker._publish_unlocked = publish
    await app.state.broker.dispatch_pending()
    assert published == ["b-1"]
    assert outbox_statuses(app)["a-2"] == ("pending", 0)


def test_runtime_outbox_uses_enqueue_time_and_begin_attempt_sequence_order(tmp_path) -> None:
    from app.models.agent_runtime import (
        BeginAttemptCommand,
        ClaimAgentRunCommand,
        QueueAgentRunCommand,
    )
    from tests.agent_runtime_testkit import create_run, make_spec, ts

    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "runtime-outbox-order.db"))
    with app.state.repository.session_factory() as db:
        before = datetime.now(UTC)
    service = app.state.agent_runtime_service
    create_run(service, specification=make_spec(run_id="run-order"), timestamp=ts(0))
    service.queue_run(
        QueueAgentRunCommand(
            command_type="queue",
            run_id="run-order",
            command_id="cmd-order-queue",
            expected_run_version=1,
            timestamp=ts(1),
            actor_reference="actor",
        )
    )
    service.claim_run(
        ClaimAgentRunCommand(
            command_type="claim",
            run_id="run-order",
            command_id="cmd-order-claim",
            expected_run_version=2,
            timestamp=ts(2),
            actor_reference="actor",
            executor_reference="worker",
        )
    )
    service.begin_attempt(
        BeginAttemptCommand(
            command_type="begin_attempt",
            run_id="run-order",
            command_id="cmd-order-begin",
            expected_run_version=3,
            timestamp=ts(3),
            actor_reference="actor",
            executor_reference="worker",
        )
    )
    with app.state.repository.session_factory() as db:
        rows = list(
            db.scalars(
                select(OutboxEventRow)
                .where(OutboxEventRow.event_type.like("agent_runtime.%"))
                .order_by(OutboxEventRow.sequence_number)
            )
        )
    begin_rows = [
        row
        for row in rows
        if row.envelope["eventId"].startswith("event-") and row.sequence_number in {4, 5}
    ]
    assert [row.sequence_number for row in begin_rows] == [4, 5]
    assert all(row.created_at.replace(tzinfo=UTC) >= before for row in rows)
    assert all(row.created_at.date() != ts(0).date() for row in rows)


@pytest.mark.asyncio
async def test_same_session_clock_skew_still_publishes_sequence_order(tmp_path) -> None:
    app = create_app(delay_ms=1, database_url=database_url(tmp_path / "outbox-skew.db"))
    base = datetime(2026, 1, 1, tzinfo=UTC)
    add_outbox(app, "seq-2", "runtime-skew", 2, created_at=base)
    add_outbox(app, "seq-1", "runtime-skew", 1, created_at=base + timedelta(seconds=5))
    add_outbox(app, "seq-3", "runtime-skew", 3, created_at=base - timedelta(seconds=5))
    published: list[str] = []

    async def publish(event, outbox_id=None):
        published.append(outbox_id)
        app.state.repository.mark_outbox(outbox_id or event.eventId, True)

    app.state.broker._publish_unlocked = publish
    await app.state.broker.dispatch_pending()
    assert published == ["seq-1", "seq-2", "seq-3"]

"""Durable scheduling uses native admission, never executable authority."""

from datetime import UTC, datetime, timedelta

import pytest

from tests.test_improvement_backlog import backlog_app  # noqa: F401


@pytest.fixture
def schedule_app(backlog_app):  # noqa: F811
    app, actor, *_ = backlog_app
    return scheduler_fixture(app, actor)


def scheduler_fixture(app, actor):
    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
    from app.models.improvement_schedule import ImprovementSchedulePolicy
    from app.self_improvement.schedule import ImprovementScheduler
    from tests.test_self_improvement import baseline

    identity = app.state.identity_service
    permission = identity.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_improvement.schedule",
            display_name="Analyze scheduled improvement",
            resource_type="administrative_function",
            action="analyze_improvement",
        ),
    )
    scope = dict(
        permission_id=permission.id,
        resource_type="administrative_function",
        resource_id="improvement_schedule",
    )
    identity.assign_permission(actor.actor_id, AssignPermissionRequest(effect="allow", **scope))
    policy = ImprovementSchedulePolicy(
        enabled=True,
        actor_id=actor.actor_id,
        repo_sha="a" * 40,
        configuration_fingerprint="b" * 64,
        safety_fingerprint="c" * 64,
        auto_admit=True,
    )
    evidence = baseline()
    calls = []

    class Source:
        def collect(self):
            calls.append("collect")
            return evidence.sources[0], evidence.observations

    scheduler = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        identity,
        policy,
        source_factory=lambda start, end: Source(),
        resources=lambda: True,
    )
    return app, actor, scheduler, policy, calls, scope


@pytest.mark.asyncio
async def test_default_off_does_not_collect_or_write(schedule_app):
    from app.models.improvement_schedule import ImprovementSchedulePolicy

    app, _, scheduler, _, calls, _ = schedule_app
    scheduler.policy = ImprovementSchedulePolicy()
    assert await scheduler.tick(datetime(2026, 10, 27, tzinfo=UTC)) is None
    assert calls == []
    assert scheduler.records() == []


@pytest.mark.asyncio
async def test_one_admission_per_window_and_restart_replays(schedule_app):
    from app.self_improvement.schedule import ImprovementScheduler

    app, _, scheduler, policy, calls, _ = schedule_app
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    assert first.outcome == "selected" and first.task_id
    restarted = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        policy,
        source_factory=lambda *args: pytest.fail("recaptured"),
        resources=lambda: True,
    )
    assert await restarted.tick(now + timedelta(seconds=30)) == first
    assert calls == ["collect"]
    assert len(scheduler.backlog.backlog.entries()) == 1
    assert len(scheduler.records()) == 2


@pytest.mark.asyncio
async def test_new_schedule_window_does_not_repeat_exhausted_runtime_findings(schedule_app):
    from app.self_improvement.engine import digest
    from app.self_improvement.schedule import ImprovementScheduler
    from tests.test_improvement_backlog import exhaust_native_task
    from tests.test_self_improvement import baseline, source

    app, _, scheduler, policy, _, _ = schedule_app
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)

    class Window:
        def __init__(self, start, end):
            self.start, self.end = start, end

        def collect(self):
            measured = baseline(
                values=(0.25, 1) if self.end >= now + timedelta(hours=2) else (0, 1),
                provenance=source(
                    source_type="runtime_history",
                    source_id="durable-runtime",
                    repo_sha="unknown",
                    configuration_digest=digest([self.start.isoformat(), self.end.isoformat()]),
                    complete=False,
                ),
            )
            return measured.sources[0], measured.observations

    scheduler.source_factory = Window
    selected = await scheduler.tick(now)
    assert selected.outcome == "selected"
    exhaust_native_task(app, selected.task_id)

    reopened = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        policy,
        source_factory=Window,
        resources=lambda: True,
    )
    repeated = await reopened.tick(now + timedelta(hours=1))
    assert repeated.baseline_id != selected.baseline_id
    assert repeated.outcome == "blocked" and repeated.task_id is None
    assert len(reopened.backlog.backlog.entries()) == 1
    renewed = await reopened.tick(now + timedelta(hours=2))
    assert renewed.outcome == "selected" and renewed.task_id != selected.task_id
    assert len(reopened.backlog.backlog.entries()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("gate", ["resource", "stop", "deny"])
async def test_controls_fail_closed_before_capture(schedule_app, gate):
    from app.core.errors import DomainError
    from app.models.identity import AssignPermissionRequest

    app, actor, scheduler, _, calls, scope = schedule_app
    if gate == "resource":
        scheduler.resources = lambda: False
    elif gate == "stop":
        app.state.repository.emergency_stop = True
        app.state.repository.persist()
    else:
        app.state.identity_service.assign_permission(
            actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
        )
    if gate == "resource":
        assert await scheduler.tick(datetime(2026, 10, 27, tzinfo=UTC)) is None
    else:
        with pytest.raises(DomainError):
            await scheduler.tick(datetime(2026, 10, 27, tzinfo=UTC))
    assert calls == [] and scheduler.records() == []


@pytest.mark.asyncio
async def test_crash_after_capture_recovers_frozen_evidence(schedule_app, monkeypatch):
    app, _, scheduler, _, calls, _ = schedule_app
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    analyze = scheduler.analyzer.analyze
    monkeypatch.setattr(
        scheduler.analyzer,
        "analyze",
        lambda *a, **k: (_ for _ in ()).throw(RuntimeError("process interrupted")),
    )
    with pytest.raises(RuntimeError, match="interrupted"):
        await scheduler.tick(now)
    assert len(scheduler.records()) == 1
    monkeypatch.setattr(scheduler.analyzer, "analyze", analyze)
    scheduler.source_factory = lambda *a: pytest.fail("must use frozen capture")
    result = await scheduler.tick(now + timedelta(hours=2))
    assert result.outcome == "selected"
    assert calls == ["collect"] and len(scheduler.records()) == 2


@pytest.mark.asyncio
async def test_crash_after_admission_recovers_native_task_reference(schedule_app, monkeypatch):
    app, _, scheduler, _, _, _ = schedule_app
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    complete = app.state.repository.complete_idempotency

    def interrupt(result, **kwargs):
        if result.command == "improvement.schedule":
            raise RuntimeError("lost cycle acknowledgement")
        return complete(result, **kwargs)

    monkeypatch.setattr(app.state.repository, "complete_idempotency", interrupt)
    with pytest.raises(RuntimeError, match="lost cycle"):
        await scheduler.tick(now)
    entry = scheduler.backlog.backlog.entries()[0]
    monkeypatch.setattr(app.state.repository, "complete_idempotency", complete)
    result = await scheduler.tick(now + timedelta(hours=2))
    assert result.outcome == "selected" and result.task_id == entry.task_id
    assert len(scheduler.backlog.backlog.entries()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["analysis", "admission", "result"])
@pytest.mark.parametrize("control", ["stop", "deny", "disable", "lease"])
async def test_every_write_rechecks_controls(schedule_app, monkeypatch, boundary, control):
    from sqlalchemy import select

    from app.core.errors import DomainError
    from app.db.models import IdempotencyRecordRow
    from app.models.identity import AssignPermissionRequest
    from app.self_improvement.repository import ImprovementRecordRow

    app, actor, scheduler, _, _, scope = schedule_app

    def revoke():
        if control == "stop":
            app.state.repository.emergency_stop = True
            app.state.repository.persist()
        elif control == "deny":
            app.state.identity_service.assign_permission(
                actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
            )
        elif control == "disable":
            scheduler.policy = scheduler.policy.model_copy(update={"enabled": False})
        else:
            with app.state.repository.session_factory() as session, session.begin():
                row = session.scalar(
                    select(IdempotencyRecordRow).where(
                        IdempotencyRecordRow.command_type == "improvement.schedule"
                    )
                )
                row.expiration_at = datetime(2020, 1, 1, tzinfo=UTC)

    if boundary == "analysis":
        original = scheduler.analyzer.repository.save_analysis

        def save(*a, **k):
            revoke()
            return original(*a, **k)

        monkeypatch.setattr(scheduler.analyzer.repository, "save_analysis", save)
    elif boundary == "admission":
        original = app.state.broker.emit

        async def emit(*a, **k):
            revoke()
            return await original(*a, **k)

        monkeypatch.setattr(app.state.broker, "emit", emit)
    else:
        original = app.state.repository.complete_idempotency

        def complete(result, **k):
            if result.command == "improvement.schedule":
                revoke()
            return original(result, **k)

        monkeypatch.setattr(app.state.repository, "complete_idempotency", complete)
    with pytest.raises(DomainError):
        await scheduler.tick(datetime(2026, 10, 27, 12, tzinfo=UTC))
    with app.state.repository.session_factory() as session:
        kinds = [row.kind for row in session.scalars(select(ImprovementRecordRow))]
    assert "schedule_result" not in kinds
    if boundary in {"analysis", "admission"}:
        assert scheduler.backlog.backlog.entries() == []
    if boundary == "analysis":
        # Existing fixture analysis is unrelated; new capture cannot become baseline.
        assert kinds.count("analysis") == 1


@pytest.mark.asyncio
async def test_two_processes_share_native_cycle_claim(schedule_app, monkeypatch):
    import asyncio

    from app.core.errors import DomainError
    from app.self_improvement.schedule import ImprovementScheduler

    app, _, scheduler, policy, _, _ = schedule_app
    entered, release = asyncio.Event(), asyncio.Event()
    emit = app.state.broker.emit

    async def paused(*a, **k):
        entered.set()
        await release.wait()
        return await emit(*a, **k)

    monkeypatch.setattr(app.state.broker, "emit", paused)
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    first = asyncio.create_task(scheduler.tick(now))
    await entered.wait()
    second = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        policy,
        source_factory=lambda *a: pytest.fail("must reuse capture"),
        resources=lambda: True,
    )
    try:
        with pytest.raises(DomainError) as caught:
            await second.tick(now)
        assert caught.value.code == "IDEMPOTENCY_REQUEST_IN_PROGRESS"
    finally:
        release.set()
        result = await first
    assert result.outcome == "selected"
    assert len(scheduler.backlog.backlog.entries()) == 1


@pytest.mark.asyncio
async def test_next_window_respects_single_active_improvement_task(schedule_app):
    _, _, scheduler, _, calls, _ = schedule_app
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    assert (await scheduler.tick(now)).outcome == "selected"
    assert (await scheduler.tick(now + timedelta(hours=1))).outcome == "blocked"
    assert len(calls) == 2
    assert len(scheduler.backlog.backlog.entries()) == 1


@pytest.mark.parametrize(
    "policy",
    [
        {"enabled": True},
        {
            "enabled": True,
            "actor_id": " operator ",
            "repo_sha": "a" * 40,
            "configuration_fingerprint": "b" * 64,
            "safety_fingerprint": "c" * 64,
        },
        {"interval_seconds": 1},
        {"lookback_seconds": 86401},
        {"auto_execute": True},
    ],
)
def test_policy_is_bounded_and_never_grants_execution(policy):
    from pydantic import ValidationError

    from app.models.improvement_schedule import ImprovementSchedulePolicy

    with pytest.raises(ValidationError):
        ImprovementSchedulePolicy(**policy)


@pytest.mark.asyncio
async def test_analysis_only_does_not_admit(schedule_app):
    _, _, scheduler, _, _, _ = schedule_app
    scheduler.policy = scheduler.policy.model_copy(update={"auto_admit": False})
    result = await scheduler.tick(datetime(2026, 10, 27, 12, tzinfo=UTC))
    assert result.outcome == "analyzed" and result.task_id is None
    assert scheduler.backlog.backlog.entries() == []


def test_api_lifecycle_default_has_no_scheduler_task(schedule_app):
    from fastapi.testclient import TestClient

    app, _, _, _, _, _ = schedule_app
    with TestClient(app):
        assert app.state.improvement_schedule_task is None
    assert not app.state.improvement_scheduler.policy.enabled


def test_denied_schedule_read_never_measures_private_policy_sources(schedule_app, monkeypatch):
    from app.core.errors import DomainError
    from app.self_improvement import schedule

    _, actor, scheduler, *_ = schedule_app

    def unreadable(_):
        raise OSError("unavailable policy source")

    monkeypatch.setattr(schedule, "policy_digest", unreadable)
    with pytest.raises(DomainError) as denied:
        scheduler.status(actor.actor_id)
    assert denied.value.code == "IMPROVEMENT_SCHEDULE_PERMISSION_DENIED"
    assert denied.value.status_code == 403


@pytest.mark.asyncio
async def test_schedule_status_requires_explicit_read_grant(schedule_app):
    from fastapi.testclient import TestClient

    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest

    app, actor, scheduler, _, _, _ = schedule_app
    app.state.improvement_scheduler = scheduler
    result = await scheduler.tick(datetime(2026, 10, 27, 12, tzinfo=UTC))
    headers = {"X-Jarvis-Actor-Id": actor.actor_id}
    # Avoid opening a second event loop after broker use; HTTP read is synchronous.
    with TestClient(app) as client:
        assert client.get("/api/self-improvement/schedule", headers=headers).status_code == 403
        permission = app.state.identity_service.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key="self_improvement.schedule_read",
                display_name="Read schedule evidence",
                resource_type="administrative_function",
                action="read_improvement",
            ),
        )
        app.state.identity_service.assign_permission(
            actor.actor_id,
            AssignPermissionRequest(
                permission_id=permission.id,
                effect="allow",
                resource_type="administrative_function",
                resource_id="improvement_schedule",
            ),
        )
        response = client.get("/api/self-improvement/schedule", headers=headers)
        assert response.status_code == 200
        assert response.json()["data"]["result"] == result.model_dump(mode="json")
        assert "observations" not in response.text
        assert "ImprovementScheduleStatus" in app.openapi()["components"]["schemas"]


@pytest.mark.asyncio
async def test_empty_runtime_window_never_invents_work(schedule_app):
    from app.models.self_improvement import SourceProvenance
    from app.self_improvement.engine import digest

    _, _, scheduler, _, _, _ = schedule_app

    class Empty:
        def collect(self):
            return SourceProvenance(
                source_type="runtime_history",
                source_id="durable-runtime",
                digest=digest([]),
                schema_version="1.0",
                repo_sha="unknown",
            ), ()

    scheduler.source_factory = lambda *a: Empty()
    result = await scheduler.tick(datetime(2026, 10, 27, 12, tzinfo=UTC))
    assert result.outcome == "empty"
    assert scheduler.backlog.backlog.entries() == []


def test_settings_validate_bounded_schedule_without_enabling_it(monkeypatch):
    from pydantic import ValidationError

    from app.core.config import Settings

    monkeypatch.delenv("JARVIS_IMPROVEMENT_SCHEDULE_JSON", raising=False)
    assert not Settings(_env_file=None).improvement_schedule_policy.enabled
    with pytest.raises(ValidationError):
        Settings(_env_file=None, JARVIS_IMPROVEMENT_SCHEDULE_JSON='{"enabled":true}')


@pytest.mark.parametrize("crash_boundary", ["capture", "admission"])
def test_real_process_crash_recovers_frozen_cycle_and_native_admission(
    schedule_app, tmp_path, crash_boundary
):
    import json
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path

    from sqlalchemy import select

    from app.db.models import TaskRow

    app, _, scheduler, policy, _, _ = schedule_app
    now = datetime.now(UTC)
    epoch = int(now.timestamp()) // policy.interval_seconds * policy.interval_seconds
    end = datetime.fromtimestamp(epoch, UTC)
    with app.state.repository.session_factory() as session, session.begin():
        task = session.scalar(select(TaskRow).order_by(TaskRow.id).limit(1))
        task.status = "failed"
        task.updated_at = end - timedelta(seconds=60)
    script = tmp_path / "scheduler_process.py"
    script.write_text(
        """
import asyncio, json, os, sys
from datetime import datetime
from app.db.session import create_database_engine, create_session_factory
from app.identity.service import IdentityService
from app.models.improvement_schedule import ImprovementSchedulePolicy
from app.repositories.sqlalchemy import SqlAlchemyRepository
from app.self_improvement.schedule import ImprovementScheduler
from app.services.events import EventBroker
database, policy_json, now, boundary = sys.argv[1:]
engine = create_database_engine(database)
sessions = create_session_factory(engine)
repository = SqlAlchemyRepository(sessions, idempotency_lease_seconds=1)
broker = EventBroker(repository)
scheduler = ImprovementScheduler(repository, broker, IdentityService(sessions),
    ImprovementSchedulePolicy.model_validate_json(policy_json), resources=lambda: True)
if boundary == "capture":
    scheduler.analyzer.analyze = lambda *a, **k: os._exit(73)
elif boundary == "admission":
    async def lose_ack(*a, **k):
        os._exit(74)
    broker._publish = lose_ack
result = asyncio.run(scheduler.tick(datetime.fromisoformat(now)))
print(result.model_dump_json(), flush=True)
engine.dispose()
""",
        encoding="utf-8",
    )
    args = [
        sys.executable,
        str(script),
        app.state.settings.database_url,
        policy.model_dump_json(),
        now.isoformat(),
    ]
    env = {**os.environ, "PYTHONPATH": str(Path.cwd())}
    crashed = subprocess.run(
        [*args, crash_boundary], cwd=Path.cwd(), env=env, capture_output=True, text=True, timeout=30
    )
    assert crashed.returncode == (73 if crash_boundary == "capture" else 74), crashed.stderr
    captures = [record for record in scheduler.records() if "snapshot_digest" in record]
    assert len(captures) == 1
    first_snapshot = captures[0]
    # Evidence changes after the actual process dies; recovery must use its capture.
    with app.state.repository.session_factory() as session, session.begin():
        task = session.scalar(select(TaskRow).order_by(TaskRow.id).limit(1))
        task.status = "completed"
    time.sleep(1.05)  # Expire the dead process's native one-second test claim.
    recovered = subprocess.run(
        [*args, "recover"], cwd=Path.cwd(), env=env, capture_output=True, text=True, timeout=30
    )
    assert recovered.returncode == 0, recovered.stderr
    result = json.loads(recovered.stdout)
    assert result["outcome"] == "selected"
    assert [record for record in scheduler.records() if "snapshot_digest" in record] == captures
    assert first_snapshot["observations"]
    entries = scheduler.backlog.backlog.entries()
    assert len(entries) == 1 and entries[0].task_id == result["task_id"]


def test_enabled_api_lifecycle_starts_and_cancels_only_its_scheduler(schedule_app):
    from fastapi.testclient import TestClient

    app, _, scheduler, policy, _, _ = schedule_app
    scheduler.resources = lambda: False
    app.state.improvement_scheduler = scheduler
    app.state.settings.improvement_schedule_json = policy.model_dump_json()
    with TestClient(app):
        task = app.state.improvement_schedule_task
        assert task is not None and not task.done()
    assert task.done() and task.cancelled()
    assert scheduler.records() == []


@pytest.mark.asyncio
async def test_inflight_cancellation_releases_only_native_uncommitted_claims(
    schedule_app, monkeypatch
):
    import asyncio

    from sqlalchemy import select

    from app.db.models import IdempotencyRecordRow

    app, _, scheduler, _, _, _ = schedule_app
    entered = asyncio.Event()
    emit = app.state.broker.emit

    async def pause(*a, **k):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(app.state.broker, "emit", pause)
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    pending = asyncio.create_task(scheduler.tick(now))
    await entered.wait()
    pending.cancel()
    with pytest.raises(asyncio.CancelledError):
        await pending
    assert scheduler.backlog.backlog.entries() == []
    with app.state.repository.session_factory() as session:
        assert not session.scalars(
            select(IdempotencyRecordRow).where(IdempotencyRecordRow.response_status == 0)
        ).all()
    monkeypatch.setattr(app.state.broker, "emit", emit)
    assert (await scheduler.tick(now)).outcome == "selected"


def configure_refill(schedule_app, maximum=2, active=1):
    from app.models.improvement_schedule import ImprovementSchedulePolicy
    from tests.test_self_improvement import baseline

    app, actor, scheduler, policy, calls, scope = schedule_app
    scheduler.policy = ImprovementSchedulePolicy.model_validate(
        {
            **policy.model_dump(),
            "maximum_admissions_per_cycle": maximum,
            "maximum_active_tasks": active,
        }
    )
    first = baseline()
    second = baseline(values=(0, 0), metric="retry_success_rate", category="reliability")

    class Frozen:
        def collect(self):
            calls.append("frozen")
            return first.sources[0], (*first.observations, *second.observations)

    scheduler.source_factory = lambda *_args: Frozen()
    return app, actor, scheduler, calls, scope


@pytest.mark.parametrize("value", [0, 5, True, "2", 1.5])
def test_active_improvement_policy_requires_bounded_integer(value):
    from pydantic import ValidationError

    from app.models.improvement_schedule import ImprovementSchedulePolicy

    with pytest.raises(ValidationError):
        ImprovementSchedulePolicy(maximum_active_tasks=value)


@pytest.mark.parametrize(
    "source", ["draft_capacity.py", "native_queue.py", "autonomous_worker/repository.py"]
)
def test_draft_capacity_source_changes_invalidate_scheduling_policy(monkeypatch, source):
    from pathlib import Path

    from app.models.improvement_schedule import ImprovementSchedulePolicy
    from app.self_improvement.schedule import policy_digest

    policy = ImprovementSchedulePolicy(maximum_review_pending_drafts=2)
    before = policy_digest(policy)
    read_text = Path.read_text

    def changed(path, *args, **kwargs):
        data = read_text(path, *args, **kwargs)
        return (
            data + "\n# different policy implementation"
            if path.as_posix().endswith("/" + source)
            else data
        )

    monkeypatch.setattr(Path, "read_text", changed)
    assert policy_digest(policy) != before


@pytest.mark.asyncio
async def test_independent_refill_uses_free_slot_while_failed_owner_remains(
    schedule_app, monkeypatch
):
    from app.self_improvement.schedule import ImprovementScheduler
    from tests.test_self_improvement import baseline

    app, _, scheduler, calls, _ = configure_refill(schedule_app, maximum=3, active=2)
    original_factory = scheduler.source_factory
    third = baseline(values=(0, 0), metric="completion_rate", category="planning")

    class ThreeScopes:
        def collect(self):
            source, observations = original_factory().collect()
            return source, (*observations, *third.observations)

    scheduler.source_factory = lambda *_args: ThreeScopes()
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    worker = app.state.task_leases.register_worker("capacity-failure", "capacity-failure")
    _, lease = app.state.task_leases.acquire_task(worker.id, task_id=first.task_id)
    app.state.task_leases.fail_task(
        first.task_id, worker.id, lease.leaseToken, {"code": "FIXTURE"}, retryable=False
    )
    monkeypatch.setattr(scheduler.analyzer, "analyze", lambda *a, **k: pytest.fail("reanalysis"))
    second = await scheduler.tick(now + timedelta(seconds=1))
    assert second.outcome == "selected" and second.task_id != first.task_id
    restarted = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        scheduler.policy,
        source_factory=lambda *a: pytest.fail("recaptured"),
        resources=lambda: True,
    )
    assert await restarted.tick(now + timedelta(seconds=2)) == second
    with app.state.repository.session_factory() as session:
        assert restarted.backlog.backlog.active_scopes_in_session(session)[0] == 2
    finish_scheduled_task(app, second.task_id)
    final = await restarted.tick(now + timedelta(seconds=3))
    assert final.outcome == "selected" and final.task_id not in (first.task_id, second.task_id)
    assert calls == ["frozen"] and len(scheduler.backlog.backlog.entries()) == 3


def finish_scheduled_task(app, task_id):
    leases = app.state.task_leases
    worker = leases.register_worker("refill-fixture", "refill-worker-" + task_id)
    _, lease = leases.acquire_task(worker.id, task_id=task_id)
    result = leases.complete_task(
        task_id, worker.id, lease.leaseToken, "Fixture evidence gathering completed"
    )
    assert result.status == "completed"


def _record_draft_handoff_fixture(app, task_id, actor_id):
    from app.db.models import AgentRuntimeCheckpointRow, AgentRuntimeRunRow, TaskRow
    from app.models.agent_runtime import AgentRunCheckpoint, AgentRunSnapshot, PauseReason
    from tests.agent_runtime_testkit import make_spec, ts

    # This test covers scheduling accounting after a native handoff. No PR is sent.
    spec = make_spec(task_id=task_id, agent_id=actor_id)
    metadata = {
        "publicationId": "publication-fixture",
        "publicationDigest": "a" * 64,
        "prNumber": 7,
    }
    checkpoint = AgentRunCheckpoint(
        checkpoint_id="review-checkpoint",
        run_id=spec.run_id,
        attempt_id="attempt-1",
        checkpoint_sequence=1,
        run_version=7,
        event_sequence=7,
        timestamp=ts(7),
        state_reference="development:fixture",
        integrity_digest="sha256:" + "b" * 64,
        resume_cursor="native-review",
        metadata=metadata,
    )
    snapshot = AgentRunSnapshot(
        specification=spec,
        state="paused",
        version=9,
        event_sequence_number=9,
        attempt_count=1,
        active_attempt_id=checkpoint.attempt_id,
        latest_checkpoint_id=checkpoint.checkpoint_id,
        created_at=ts(0),
        paused_at=ts(9),
        pause_reason=PauseReason(
            code="development_pull_request_review_required",
            detail="Native draft awaits review.",
            timestamp=ts(8),
            resume_state="running",
            metadata=metadata,
        ),
    )
    leases = app.state.task_leases
    worker = leases.register_worker("native-review-fixture", "native-review-fixture")
    _, lease = leases.acquire_task(worker.id, task_id=task_id)
    with leases._write() as session:
        leases.pause_for_review_in_session(
            session, task_id, worker.id, lease.leaseToken, "publication:publication-fixture"
        )
        assert session.get(TaskRow, task_id).status == "under_review"
        session.add(
            AgentRuntimeRunRow(
                run_id=spec.run_id,
                task_id=task_id,
                agent_id=actor_id,
                state="paused",
                version=9,
                event_sequence_number=9,
                attempt_count=1,
                active_attempt_id=checkpoint.attempt_id,
                latest_checkpoint_id=checkpoint.checkpoint_id,
                recovery_status="none",
                created_at=ts(0),
                updated_at=ts(9),
                specification_json=spec.model_dump_json(),
                snapshot_json=snapshot.model_dump_json(),
            )
        )
        session.flush()
        session.add(
            AgentRuntimeCheckpointRow(
                checkpoint_id=checkpoint.checkpoint_id,
                run_id=spec.run_id,
                attempt_id=checkpoint.attempt_id,
                checkpoint_sequence=1,
                contract_json=checkpoint.model_dump_json(),
            )
        )
        leases._add_event(
            session,
            "development.draft_review_handoff",
            "Native draft fixture",
            task_id=task_id,
            actor_identity_id=actor_id,
            payload={
                **metadata,
                "runId": spec.run_id,
                "attemptId": checkpoint.attempt_id,
                "checkpointId": checkpoint.checkpoint_id,
                "reviewProof": "b" * 64,
            },
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("draft_limit", [0, 1, 2])
async def test_settled_draft_retains_scope_and_obeys_separate_review_capacity(
    schedule_app, draft_limit
):
    from app.db.models import AgentRuntimeCheckpointRow

    app, actor, scheduler, _, _ = configure_refill(schedule_app)
    scheduler.policy = scheduler.policy.model_copy(
        update={"maximum_review_pending_drafts": draft_limit}
    )
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    _record_draft_handoff_fixture(app, first.task_id, actor.actor_id)
    with app.state.repository.session_factory() as session:
        backlog = scheduler.backlog.backlog
        total, scopes = backlog.active_scopes_in_session(session)
        assert total == len(scopes) == 1
        assert backlog.draft_aware_capacity(session) == (0, 1)
        capacity = scheduler.admission_capacity(session)
        assert capacity.work_slots_used == (0 if draft_limit else 1)
        assert capacity.drafts_pending_review == (1 if draft_limit else None)
        assert capacity.blocker == {0: "work_limit", 1: "draft_limit", 2: None}[draft_limit]
    next_result = await scheduler.tick(now + timedelta(seconds=1))
    assert (next_result.task_id != first.task_id) == (draft_limit == 2)
    assert len(backlog.entries()) == (2 if draft_limit == 2 else 1)
    with app.state.task_leases._write() as session:
        checkpoint = session.get(AgentRuntimeCheckpointRow, ("review-checkpoint", "run-1"))
        checkpoint.contract_json = "{}"
        assert backlog.draft_aware_capacity(session) == (2 if draft_limit == 2 else 1, 0)


@pytest.mark.asyncio
async def test_native_completion_refills_frozen_window_without_reanalysis(
    schedule_app, monkeypatch
):
    from app.self_improvement.schedule import ImprovementScheduler

    app, actor, scheduler, calls, _ = configure_refill(schedule_app)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    assert first.outcome == "selected"
    assert await scheduler.tick(now + timedelta(seconds=1)) == first
    finish_scheduled_task(app, first.task_id)
    monkeypatch.setattr(
        scheduler.analyzer, "analyze", lambda *a, **k: pytest.fail("reanalysed completed cycle")
    )
    second = await scheduler.tick(now + timedelta(seconds=2))
    assert second.outcome == "selected" and second.task_id != first.task_id
    assert calls == ["frozen"] and len(scheduler.backlog.backlog.entries()) == 2
    assert app.state.repository.get_task_durable(second.task_id).createdBy == actor.actor_id
    restarted = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        scheduler.policy,
        source_factory=lambda *a: pytest.fail("recaptured"),
        resources=lambda: True,
    )
    assert await restarted.tick(now + timedelta(seconds=3)) == second
    finish_scheduled_task(app, second.task_id)
    assert await restarted.tick(now + timedelta(seconds=4)) == second
    assert len(restarted.backlog.backlog.entries()) == 2
    with app.state.repository.session_factory() as session:
        from app.self_improvement.engine import digest
        from app.self_improvement.repository import ImprovementRecordRow

        original = session.get(
            ImprovementRecordRow, digest(["improvement-schedule-result-v1", first.capture_id])
        )
        assert original.payload == first.model_dump(mode="json")


@pytest.mark.asyncio
async def test_explicit_single_admission_policy_retains_window_limit(schedule_app):
    app, _, scheduler, calls, _ = configure_refill(schedule_app, maximum=1)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    assert await scheduler.tick(now + timedelta(seconds=5)) == first
    assert calls == ["frozen"] and len(scheduler.backlog.backlog.entries()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("delay", [2, 7200])
async def test_refill_task_ack_loss_recovers_without_duplicate(schedule_app, monkeypatch, delay):
    app, _, scheduler, calls, _ = configure_refill(schedule_app)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    publish = app.state.broker._publish

    async def lose(*a, **k):
        raise RuntimeError("refill acknowledgement lost")

    monkeypatch.setattr(app.state.broker, "_publish", lose)
    with pytest.raises(RuntimeError, match="refill acknowledgement"):
        await scheduler.tick(now + timedelta(seconds=1))
    assert len(scheduler.backlog.backlog.entries()) == 2
    monkeypatch.setattr(app.state.broker, "_publish", publish)
    scheduler.source_factory = lambda *a: pytest.fail("lost refill must recover before new capture")
    recovered = await scheduler.tick(now + timedelta(seconds=delay))
    assert recovered.task_id != first.task_id and recovered.outcome == "selected"
    assert len(scheduler.backlog.backlog.entries()) == 2 and calls == ["frozen"]


@pytest.mark.asyncio
@pytest.mark.parametrize("control", ["stop", "deny", "disable", "resource"])
async def test_refill_controls_never_admit_new_task(schedule_app, control):
    from app.core.errors import DomainError
    from app.models.identity import AssignPermissionRequest

    app, actor, scheduler, _, scope = configure_refill(schedule_app)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    if control == "stop":
        app.state.repository.emergency_stop = True
        app.state.repository.persist()
    elif control == "deny":
        app.state.identity_service.assign_permission(
            actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
        )
    elif control == "disable":
        scheduler.policy = scheduler.policy.model_copy(update={"enabled": False})
    else:
        scheduler.resources = lambda: False
    if control in {"resource", "disable"}:
        assert await scheduler.tick(now + timedelta(seconds=1)) is None
    else:
        with pytest.raises(DomainError):
            await scheduler.tick(now + timedelta(seconds=1))
    assert len(scheduler.backlog.backlog.entries()) == 1


@pytest.mark.asyncio
async def test_two_refill_ticks_have_one_native_winner(schedule_app, monkeypatch):
    import asyncio

    from app.core.errors import DomainError
    from app.self_improvement.schedule import ImprovementScheduler

    app, _, scheduler, _, _ = configure_refill(schedule_app)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    entered, proceed = asyncio.Event(), asyncio.Event()
    emit = app.state.broker.emit

    async def paused(*a, **k):
        entered.set()
        await proceed.wait()
        return await emit(*a, **k)

    monkeypatch.setattr(app.state.broker, "emit", paused)
    pending = asyncio.create_task(scheduler.tick(now + timedelta(seconds=1)))
    await asyncio.wait_for(entered.wait(), 2)
    other = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        scheduler.policy,
        source_factory=lambda *a: pytest.fail("recaptured"),
        resources=lambda: True,
    )
    try:
        with pytest.raises(DomainError) as error:
            await other.tick(now + timedelta(seconds=1))
        assert error.value.code == "IDEMPOTENCY_REQUEST_IN_PROGRESS"
    finally:
        proceed.set()
        selected = await pending
    assert selected.task_id != first.task_id and len(scheduler.backlog.backlog.entries()) == 2


@pytest.mark.asyncio
async def test_retryable_failed_work_keeps_refill_waiting(schedule_app):
    app, _, scheduler, _, _ = configure_refill(schedule_app)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    leases = app.state.task_leases
    worker = leases.register_worker("refill-failure", "refill-failure")
    _, lease = leases.acquire_task(worker.id, task_id=first.task_id)
    leases.fail_task(
        first.task_id, worker.id, lease.leaseToken, {"code": "FIXTURE"}, retryable=False
    )
    assert await scheduler.tick(now + timedelta(seconds=1)) == first
    assert len(scheduler.backlog.backlog.entries()) == 1


def allow_schedule_read(app, actor):
    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest

    permission = app.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="refill.read",
            display_name="Read refill",
            resource_type="administrative_function",
            action="read_improvement",
        ),
    )
    app.state.identity_service.assign_permission(
        actor.actor_id,
        AssignPermissionRequest(
            permission_id=permission.id,
            effect="allow",
            resource_type="administrative_function",
            resource_id="improvement_schedule",
        ),
    )
    return permission.id


@pytest.mark.asyncio
async def test_schedule_status_cannot_disclose_a_refill_after_read_revocation(
    schedule_app, monkeypatch
):
    import asyncio

    from app.core.errors import DomainError
    from app.models.identity import AssignPermissionRequest

    app, actor, scheduler, _, _ = configure_refill(schedule_app)
    permission_id = allow_schedule_read(app, actor)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    identity = scheduler.identity
    check = identity.check_resource_access
    loop = asyncio.get_running_loop()
    written = []

    def concurrent(*args, **kwargs):
        decision = check(*args, **kwargs)
        if args[3] == "read_improvement":
            assert decision.allowed
            monkeypatch.setattr(identity, "check_resource_access", check)
            identity.assign_permission(
                actor.actor_id,
                AssignPermissionRequest(
                    permission_id=permission_id,
                    effect="deny",
                    resource_type="administrative_function",
                    resource_id="improvement_schedule",
                ),
            )
            refill = asyncio.run_coroutine_threadsafe(
                scheduler.tick(now + timedelta(seconds=1)), loop
            )
            written.append(refill.result(timeout=30))
        return decision

    monkeypatch.setattr(identity, "check_resource_access", concurrent)
    earlier = await asyncio.to_thread(scheduler.status, actor.actor_id)
    assert len(written) == 1 and written[0].task_id != first.task_id
    assert not earlier.refills and earlier.admission_capacity.work_slots_used == 0
    with pytest.raises(DomainError) as denied:
        scheduler.status(actor.actor_id)
    assert denied.value.code == "IMPROVEMENT_SCHEDULE_PERMISSION_DENIED"


@pytest.mark.asyncio
async def test_status_uses_one_snapshot_during_concurrent_refill(schedule_app, monkeypatch):
    import asyncio

    app, actor, scheduler, _, _ = configure_refill(schedule_app)
    allow_schedule_read(app, actor)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    measure = scheduler.admission_capacity
    loop = asyncio.get_running_loop()
    written = []

    def concurrent_refill(session):
        capacity = measure(session)
        monkeypatch.setattr(scheduler, "admission_capacity", measure)
        # The writer commits a real refill between the two halves of status.
        refill = asyncio.run_coroutine_threadsafe(scheduler.tick(now + timedelta(seconds=1)), loop)
        written.append(refill.result(timeout=30))
        return capacity

    monkeypatch.setattr(scheduler, "admission_capacity", concurrent_refill)
    earlier = await asyncio.to_thread(scheduler.status, actor.actor_id)
    assert len(written) == 1 and written[0].task_id != first.task_id
    assert earlier.admission_capacity.work_slots_used == 0
    assert not earlier.refills and earlier.pending_refill is None
    later = scheduler.status(actor.actor_id)
    assert later.admission_capacity.work_slots_used == 1
    assert later.refills[0].selection.entry.task_id == written[0].task_id


@pytest.mark.asyncio
async def test_refill_history_and_tasks_reach_existing_http_state(schedule_app):
    import httpx
    from sqlalchemy import select

    from app.db.models import AuditEventRow, OutboxEventRow

    app, actor, scheduler, _, _ = configure_refill(schedule_app)
    app.state.improvement_scheduler = scheduler
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    second = await scheduler.tick(now + timedelta(seconds=1))
    allow_schedule_read(app, actor)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        response = await client.get(
            "/api/self-improvement/schedule", headers={"X-Jarvis-Actor-Id": actor.actor_id}
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["result"] == first.model_dump(mode="json")
        assert data["maximum_admissions_per_cycle"] == 2
        assert data["maximum_active_tasks"] == 1
        assert data["admission_capacity"] == {
            "work_slots_used": 1,
            "drafts_pending_review": None,
            "blocker": "work_limit",
        }
        assert data["refills"][0]["selection"]["entry"]["task_id"] == second.task_id
        finish_scheduled_task(app, second.task_id)
        later = await client.get(
            "/api/self-improvement/schedule", headers={"X-Jarvis-Actor-Id": actor.actor_id}
        )
        after = later.json()["data"]
        assert after["admission_capacity"] == {
            "work_slots_used": 0,
            "drafts_pending_review": None,
            "blocker": None,
        }
        assert after["result"] == data["result"] and after["refills"] == data["refills"]
        tasks = (await client.get("/api/tasks")).json()["data"]
        assert {first.task_id, second.task_id} <= {task["id"] for task in tasks}
    with app.state.repository.session_factory() as session:
        assert session.scalar(select(AuditEventRow).where(AuditEventRow.task_id == second.task_id))
        assert session.scalar(
            select(OutboxEventRow).where(
                OutboxEventRow.envelope["taskId"].as_string() == second.task_id
            )
        )


@pytest.mark.asyncio
async def test_real_process_refill_ack_loss_recovers_across_window(schedule_app):
    import os
    import subprocess
    import sys
    import time
    from pathlib import Path

    app, _, scheduler, calls, _ = configure_refill(schedule_app)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    script = """
import asyncio, os, sys
from datetime import datetime
from app.main import create_app
from app.models.improvement_schedule import ImprovementSchedulePolicy
from app.self_improvement.schedule import ImprovementScheduler
app=create_app(database_url=sys.argv[1])
app.state.repository.idempotency_lease_seconds=1
policy=ImprovementSchedulePolicy.model_validate_json(sys.argv[2])
def no_source(*args): raise AssertionError('refill recaptured source')
scheduler=ImprovementScheduler(app.state.repository,app.state.broker,app.state.identity_service,policy,source_factory=no_source,resources=lambda:True)
async def crash(*args,**kwargs): os._exit(75)
app.state.broker._publish=crash
asyncio.run(scheduler.tick(datetime.fromisoformat(sys.argv[3])))
raise AssertionError('no crash')
"""
    stopped = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            app.state.settings.database_url,
            scheduler.policy.model_dump_json(),
            now.isoformat(),
        ],
        cwd=Path.cwd(),
        env={
            **os.environ,
            "PYTHONPATH": str(Path.cwd()),
            "JARVIS_DATABASE_URL": app.state.settings.database_url,
        },
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert stopped.returncode == 75, stopped.stderr
    assert len(scheduler.backlog.backlog.entries()) == 2
    time.sleep(1.05)
    scheduler.source_factory = lambda *a: pytest.fail("lost native refill must recover first")
    recovered = await scheduler.tick(now + timedelta(hours=2))
    assert recovered.task_id != first.task_id and recovered.outcome == "selected"
    assert calls == ["frozen"] and len(scheduler.backlog.backlog.entries()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["admission", "record"])
@pytest.mark.parametrize("control", ["stop", "disable", "lease"])
async def test_refill_writes_recheck_original_control(schedule_app, monkeypatch, boundary, control):
    from sqlalchemy import select

    from app.core.errors import DomainError
    from app.db.models import IdempotencyRecordRow

    app, _, scheduler, _, _ = configure_refill(schedule_app)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)

    def revoke():
        if control == "stop":
            app.state.repository.emergency_stop = True
            app.state.repository.persist()
        elif control == "disable":
            scheduler.policy = scheduler.policy.model_copy(update={"enabled": False})
        else:
            with app.state.repository.session_factory.begin() as session:
                row = session.scalar(
                    select(IdempotencyRecordRow).where(
                        IdempotencyRecordRow.command_type == "improvement.schedule",
                        IdempotencyRecordRow.idempotency_key.like("improvement-schedule-refill-%"),
                    )
                )
                row.expiration_at = datetime(2020, 1, 1, tzinfo=UTC)

    if boundary == "admission":
        emit = app.state.broker.emit

        async def intercept(*a, **k):
            revoke()
            return await emit(*a, **k)

        monkeypatch.setattr(app.state.broker, "emit", intercept)
    else:
        complete = app.state.repository.complete_idempotency

        def intercept(result, **kwargs):
            if result.command == "improvement.schedule" and result.key.startswith(
                "improvement-schedule-refill-"
            ):
                revoke()
            return complete(result, **kwargs)

        monkeypatch.setattr(app.state.repository, "complete_idempotency", intercept)
    with pytest.raises(DomainError):
        await scheduler.tick(now + timedelta(seconds=1))
    assert len(scheduler.backlog.backlog.entries()) == (1 if boundary == "admission" else 2)
    with app.state.repository.session_factory() as session:
        from app.self_improvement.repository import ImprovementRecordRow

        assert not session.scalar(
            select(ImprovementRecordRow).where(ImprovementRecordRow.kind == "schedule_refill")
        )


def test_existing_background_scheduler_refills_after_native_completion(schedule_app, monkeypatch):
    import asyncio
    import time

    from fastapi.testclient import TestClient

    import app.main as main_module

    app, _, scheduler, calls, _ = configure_refill(schedule_app)
    app.state.improvement_scheduler = scheduler
    app.state.settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    original_tick = scheduler.tick

    async def frozen_tick():
        return await original_tick(datetime(2026, 12, 2, 12, tzinfo=UTC))

    monkeypatch.setattr(scheduler, "tick", frozen_tick)

    class TestClock:
        def __getattr__(self, name):
            return getattr(asyncio, name)

        async def sleep(self, seconds):
            await asyncio.sleep(0.02 if seconds == 60 else seconds)

    monkeypatch.setattr(main_module, "asyncio", TestClock())
    with TestClient(app) as client:
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            entries = scheduler.backlog.backlog.entries()
            if entries:
                break
            time.sleep(0.01)
        assert len(entries) == 1
        finish_scheduled_task(app, entries[0].task_id)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            entries = scheduler.backlog.backlog.entries()
            if len(entries) == 2:
                break
            time.sleep(0.01)
        assert len(entries) == 2 and calls == ["frozen"]
        tasks = client.get("/api/tasks").json()["data"]
        assert {entry.task_id for entry in entries} <= {task["id"] for task in tasks}
        assert (
            app.state.improvement_schedule_task and not app.state.improvement_schedule_task.done()
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("damage", ["intent", "refill", "entry"])
async def test_refill_corruption_does_not_create_more_work(schedule_app, damage):
    from sqlalchemy import select

    from app.self_improvement.repository import ImprovementRecordRow

    app, _, scheduler, _, _ = configure_refill(schedule_app, maximum=3)
    now = datetime(2026, 12, 2, 12, tzinfo=UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    second = await scheduler.tick(now + timedelta(seconds=1))
    finish_scheduled_task(app, second.task_id)
    kind = {"intent": "refill_intent", "refill": "schedule_refill", "entry": "backlog_entry"}[
        damage
    ]
    with app.state.repository.session_factory.begin() as session:
        row = session.scalar(
            select(ImprovementRecordRow)
            .where(ImprovementRecordRow.kind == kind)
            .order_by(ImprovementRecordRow.created_at.desc())
        )
        row.payload = {**row.payload, "baseline_id": "0" * 64}
    with pytest.raises(ValueError):
        await scheduler.tick(now + timedelta(seconds=2))
    assert len(scheduler.backlog.backlog.entries()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "change",
    [None, "disabled", "different_actor", "remote_mode", "model_changed", "hybrid", "hybrid_drift"],
)
async def test_scheduled_planning_resumes_queue_and_requires_live_local_policy(
    schedule_app, monkeypatch, tmp_path, change
):
    import httpx

    from app.autonomous_worker.provisioning import configure_task_actor
    from app.core.errors import DomainError
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, actor, scheduler, policy, _, _ = schedule_app
    settings = app.state.settings
    provider, profile_file, data = await prepare_planner_fixture(
        app, scheduler, policy, actor, tmp_path
    )
    if change in {"hybrid", "hybrid_drift"}:
        from pydantic import SecretStr

        from app.model_providers.free_endpoints import compatible_endpoint
        from app.model_providers.openai_compatible import OpenAICompatibleProvider
        from tests.test_free_ai_capacity import allowance

        grant = allowance(capabilities=provider.capabilities)
        settings.model_free_allowances_json = f"[{grant.model_dump_json()}]"
        settings.model_execution_mode = provider.execution_mode = "free_only"
        settings.model_verified_cloud_enabled = True
        remote = OpenAICompatibleProvider(
            name=grant.provider,
            base_url=compatible_endpoint(grant),
            api_key=SecretStr("test-key"),
            default_model="model",
            capabilities=provider.capabilities,
            execution_mode="free_only",
            free_allowance=grant,
        )
        monkeypatch.setattr(remote, "free_eligible", lambda *_: pytest.fail("remote probe"))
        await app.state.model_router.registry.register(remote)
        execute = app.state.model_router.execute

        async def local_only(**kwargs):
            route = kwargs["requirements"]
            assert route.provider_allowlist == {provider.name}
            assert not route.allow_remote and not route.allow_fallback
            assert not route.allow_quota_fallback and route.maximum_fallbacks == 0
            return await execute(**kwargs)

        monkeypatch.setattr(app.state.model_router, "execute", local_only)

    now = datetime.now(UTC)
    result = await scheduler.tick(now)
    run_id = RUN_PREFIX + result.task_id
    runtime = app.state.agent_runtime_service
    with pytest.raises(DomainError) as missing_profile:
        await queue_scheduled_planning(app, scheduler)
    assert missing_profile.value.code == "SCHEDULED_PLANNING_UNAVAILABLE"
    profile_file.write_bytes(data)
    await queue_scheduled_planning(app, scheduler)
    assert runtime.repository.load_run(run_id) is None  # Scheduler grants alone are insufficient.
    assert configure_task_actor(app, result.task_id, actor.stable_key) == actor.actor_id

    handle = runtime.handle_authorized

    def interrupt(command, *args, **kwargs):
        if command.command_type == "queue":
            raise OSError("interrupted after creation")
        return handle(command, *args, **kwargs)

    monkeypatch.setattr(runtime, "handle_authorized", interrupt)
    with pytest.raises(OSError, match="interrupted after creation"):
        await queue_scheduled_planning(app, scheduler)
    assert runtime.repository.load_run(run_id).state == "created"

    monkeypatch.setattr(runtime, "handle_authorized", handle)
    await scheduler.tick(now)
    await queue_scheduled_planning(app, scheduler)
    queued = runtime.repository.load_run(run_id)
    assert queued.state == "queued"
    await queue_scheduled_planning(app, scheduler)
    assert runtime.repository.load_run(run_id).version == queued.version

    if change == "disabled":
        settings.improvement_schedule_json = policy.model_dump_json()
    elif change == "different_actor":
        settings.improvement_schedule_json = scheduler.policy.model_copy(
            update={"actor_id": "different-actor"}
        ).model_dump_json()
    elif change == "remote_mode":
        settings.model_execution_mode = "free_only"

    calls = []

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        transport=httpx.MockTransport(
            planner_fixture_transport(
                calls, "model_changed" if change == "hybrid_drift" else change
            )
        ),
    ) as client:
        provider._client = client
        worker = app.state.task_leases.register_worker("schedule-fixture", "schedule-fixture", 60)
        result = await app.state.autonomous_worker_service.run_once(
            worker.id, task_id=result.task_id
        )

    if change in {None, "hybrid"}:
        assert result.stage == "human_review_required"
        assert result.requiresHumanReview is False
        assert len(calls) == 1
        assert calls[0]["options"]["num_predict"] == 1536

        from app.models.result_review import ReviewResultCommand
        from app.result_review.provisioning import configure_result_reviewer
        from tests.test_result_review import decision_body

        settings.improvement_schedule_json = policy.model_dump_json()
        reviewer = configure_result_reviewer(app.state.identity_service)
        review = app.state.result_review_service
        (item,) = review.pending(reviewer)
        assert item.canDraftDevelopment
        command = ReviewResultCommand.model_validate(
            decision_body(item.model_dump(mode="json"), reviewer)
            | {"development_request": "Implement the measured improvement in the selected files."}
        )
        receipt = review.decide(reviewer, command)
        assert receipt.taskId == result.taskId
        assert receipt.artifactId is not None
        assert review.decide(reviewer, command) == receipt
        assert app.state.repository.get_task_durable(result.taskId).status == "completed"
        successor = app.state.repository.get_task_durable(receipt.developmentTaskId)
        assert successor.parentTaskId == result.taskId
        assert successor.status == "queued"
        assert successor.statusMessage == "Awaiting development approval"

        from app.development_agent.dispatch import DevelopmentDispatchService
        from app.self_improvement.backlog_repository import ImprovementBacklogRepository

        backlog = ImprovementBacklogRepository
        dispatch = DevelopmentDispatchService(app)
        with scheduler.sessions() as session:
            with pytest.raises(DomainError) as unreadable:
                dispatch.improvement_evidence(session, actor, successor.id)
            assert unreadable.value.code == "RESULT_REVIEW_PERMISSION_DENIED"
            reviewer_actor = runtime.authenticate_actor(reviewer)
            assert dispatch.improvement_evidence(session, reviewer_actor, successor.id)
        with scheduler.sessions() as session:
            evidence = backlog.development_evidence_in_session(session, successor.id)
            assert evidence.entry.task_id == result.taskId
            assert evidence.reviewed_plan.artifact_id == receipt.artifactId
            assert evidence.reviewed_plan.result_hash == receipt.resultHash
            assert evidence.reviewed_plan.result == result.result
            assert backlog.active_scopes_in_session(session)[0] == 1

        with scheduler.sessions.begin() as session:
            from app.db.models import ResultArtifactContentRow

            session.get(ResultArtifactContentRow, receipt.artifactId).content += " "
        with scheduler.sessions() as session, pytest.raises(DomainError) as corrupted:
            backlog.development_evidence_in_session(session, successor.id)
        assert corrupted.value.code == "IMPROVEMENT_BACKLOG_LINEAGE_INVALID"
    elif change in {"model_changed", "hybrid_drift"}:
        assert calls == []
        assert result.failureCode == "scheduled_planner_not_qualified"
        assert result.requestCount == 0
    else:
        assert calls == []
        assert result is None
        assert runtime.repository.load_run(run_id).state == "queued"


async def prepare_planner_fixture(app, scheduler, policy, actor, tmp_path):
    import json
    from hashlib import sha256

    from app.model_providers.contracts import ModelCapability
    from app.model_providers.ollama import OllamaProvider
    from app.model_qualification.runner import run_fixture_qualification

    settings = app.state.settings
    settings.data_directory = tmp_path
    # Controlled test data stands in for an installed profile. The underlying
    # fixture run remains scripted and carries no real qualification.
    (fixture,) = await run_fixture_qualification(
        personas=("fixture-model/qualified",), roles=["planner"]
    )
    profile = fixture.model_dump(mode="json") | {
        "inference_mode": "installed_local",
        "warnings": [],
        "provider": "fixture",
        "model": "fixture-model",
        "run": {"local_model_digest": "a" * 64},
    }
    data = json.dumps(profile).encode()
    profile_hash = sha256(data).hexdigest()
    directory = tmp_path / "model-qualification"
    directory.mkdir()
    profile_file = directory / f"{profile_hash}.json"
    scheduler.policy = policy.model_copy(
        update={"queue_planning": True, "planner_profile_sha256": profile_hash}
    )
    settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    settings.autonomous_worker_actor_id = actor.actor_id
    settings.autonomous_worker_enabled = True
    settings.model_execution_mode = "local_only"
    provider = OllamaProvider(
        name="fixture",
        default_model="fixture-model",
        base_url="http://127.0.0.1:9",
        execution_mode="local_only",
        capabilities=frozenset({ModelCapability.CHAT, ModelCapability.STRUCTURED_OUTPUT}),
    )
    app.state.model_router.registry._providers = {provider.name: provider}

    return provider, profile_file, data


def planner_fixture_transport(calls, change=None):
    import json

    import httpx

    from tests.test_autonomous_worker import VALID_RESULT

    def transport(request):
        if request.method == "GET":
            digest = "b" * 64 if change == "model_changed" else "a" * 64
            return httpx.Response(
                200, json={"models": [{"name": "fixture-model", "digest": digest}]}
            )
        calls.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "model": "fixture-model",
                "message": {
                    "role": "assistant",
                    "content": json.dumps(VALID_RESULT | {"requiresHumanReview": False}),
                },
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 20,
                "eval_count": 40,
            },
        )

    return transport


async def accepted_scheduled_development(app, tmp_path, operator_request):
    """Use the real scheduler, planner, and review services with scripted inference."""
    import httpx

    from app.autonomous_worker.provisioning import configure_task_actor
    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
    from app.models.result_review import ReviewResultCommand
    from app.result_review.provisioning import configure_result_reviewer
    from app.self_improvement.scheduled_planning import queue_scheduled_planning
    from tests.test_agent_runtime_authorization import create_actor
    from tests.test_result_review import decision_body

    identity = app.state.identity_service
    runtime = app.state.agent_runtime_service
    planner = runtime.authenticate_actor(create_actor(app, "cycle-planner"))
    select_permission = identity.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_improvement.select",
            display_name="Select improvement",
            resource_type="administrative_function",
            action="select_improvement",
        ),
    )
    identity.assign_permission(
        planner.actor_id,
        AssignPermissionRequest(
            permission_id=select_permission.id,
            effect="allow",
            resource_type="administrative_function",
            resource_id="improvement_backlog",
        ),
    )
    _, _, scheduler, policy, _, _ = scheduler_fixture(app, planner)
    settings = app.state.settings
    previous = (
        settings.data_directory,
        settings.autonomous_worker_actor_id,
        settings.autonomous_worker_enabled,
        settings.model_execution_mode,
        settings.improvement_schedule_json,
        app.state.model_router.registry._providers,
    )
    try:
        provider, profile_file, data = await prepare_planner_fixture(
            app, scheduler, policy, planner, tmp_path
        )
        profile_file.write_bytes(data)
        selected = await scheduler.tick()
        configure_task_actor(app, selected.task_id, planner.stable_key)
        await queue_scheduled_planning(app, scheduler)
        calls = []
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:9",
            transport=httpx.MockTransport(planner_fixture_transport(calls)),
        ) as client:
            provider._client = client
            worker = app.state.task_leases.register_worker("cycle-planner", "cycle-planner", 60)
            output = await app.state.autonomous_worker_service.run_once(
                worker.id, task_id=selected.task_id
            )
        assert output.stage == "human_review_required" and len(calls) == 1
        reviewer = configure_result_reviewer(identity)
        service = app.state.result_review_service
        (item,) = service.pending(reviewer)
        receipt = service.decide(
            reviewer,
            ReviewResultCommand.model_validate(
                decision_body(item.model_dump(mode="json"), reviewer)
                | {"development_request": operator_request}
            ),
        )
        assert receipt.taskId == selected.task_id and receipt.developmentTaskId
        return receipt
    finally:
        (
            settings.data_directory,
            settings.autonomous_worker_actor_id,
            settings.autonomous_worker_enabled,
            settings.model_execution_mode,
            settings.improvement_schedule_json,
            app.state.model_router.registry._providers,
        ) = previous


def scheduler_after_development(app, successor_id, first_window):
    from app.models.improvement_schedule import ImprovementSchedulePolicy
    from app.self_improvement.backlog_repository import ImprovementBacklogRepository
    from app.self_improvement.schedule import ImprovementScheduler
    from tests.test_self_improvement import baseline, source

    with app.state.repository.session_factory() as session:
        evidence = ImprovementBacklogRepository.development_evidence_in_session(
            session, successor_id
        )
    assert evidence.reviewed_plan.development_task_id == successor_id
    actor = app.state.agent_runtime_service.authenticate_actor(evidence.entry.selected_by)
    policy = ImprovementSchedulePolicy(
        enabled=True,
        actor_id=actor.actor_id,
        repo_sha="a" * 40,
        configuration_fingerprint="b" * 64,
        safety_fingerprint="c" * 64,
        auto_admit=True,
    )

    class Window:
        def __init__(self, start, end):
            self.end = end

        def collect(self):
            measured = baseline(
                values=(0.25, 1) if self.end >= first_window + timedelta(hours=2) else (0, 1),
                provenance=source(source_id="reconcile-" + self.end.isoformat()),
            )
            return measured.sources[0], measured.observations

    return ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        policy,
        source_factory=Window,
        resources=lambda: True,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("cancelled_after_exhaustion", [False, True])
async def test_exhausted_reviewed_successor_requires_new_material_evidence(
    tmp_path, cancelled_after_exhaustion
):
    from app.main import create_app
    from app.self_improvement.candidate_repository import CandidateRepository
    from tests.test_improvement_backlog import exhaust_native_task
    from tests.test_persistence import database_url

    app = create_app(database_url=database_url(tmp_path / "successor-outcomes.db"))
    try:
        review = await accepted_scheduled_development(
            app, tmp_path, "Implement a bounded change for this finding."
        )
        now = datetime(2026, 10, 27, 12, tzinfo=UTC)
        scheduler = scheduler_after_development(app, review.developmentTaskId, now)
        active = await scheduler.tick(now)
        assert active.outcome == "blocked" and active.task_id is None
        exhaust_native_task(app, review.developmentTaskId)
        if cancelled_after_exhaustion:
            app.state.task_leases.cancel_task(review.developmentTaskId)

        repeated = await scheduler.tick(now + timedelta(hours=1))
        assert repeated.baseline_id != active.baseline_id
        assert repeated.outcome == "blocked" and repeated.task_id is None
        available = CandidateRepository(app.state.repository.session_factory).get_candidates()
        assert all(item.baseline_id != repeated.baseline_id for item in available)

        reconstructed = scheduler_after_development(app, review.developmentTaskId, now)
        next_work = await reconstructed.tick(now + timedelta(hours=2))
        assert next_work.outcome == "selected" and next_work.task_id not in {
            review.taskId,
            review.developmentTaskId,
        }
        assert await reconstructed.tick(now + timedelta(hours=2)) == next_work
        assert len(reconstructed.backlog.backlog.entries()) == 2
    finally:
        app.state.engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("unavailable", "drift"),
    [
        ("manifest", False),
        ("manifest", True),
        ("context", False),
        ("latency", False),
        ("reliability", False),
        ("duplicate_profiles", False),
    ],
)
async def test_planner_pool_falls_through_before_queue_and_pins_the_selected_model(
    schedule_app, tmp_path, monkeypatch, caplog, unavailable, drift
):
    import json
    from hashlib import sha256

    import httpx

    from app.autonomous_worker.provisioning import configure_task_actor
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, actor, scheduler, policy, _, _ = schedule_app
    provider, original, data = await prepare_planner_fixture(
        app, scheduler, policy, actor, tmp_path
    )
    available_digest = "a" * 64
    entries = {
        "strongest": ("b" * 64, 1.0, "qualified"),
        "eligible": (available_digest, 0.9, "qualified"),
        "conditional": ("c" * 64, 1.0, "conditional"),
        "alternate": (
            "d" * 64,
            0.9 if unavailable in {"latency", "reliability"} else 0.8,
            "qualified",
        ),
    }
    pins = {}
    for model, (manifest, score, verdict) in entries.items():
        profile = json.loads(data)
        profile["model"] = model
        profile["run"]["local_model_digest"] = manifest
        profile["roles"]["planner"].update(score=score, qualification=verdict)
        evidence = profile["roles"]["planner"]["evidence"]
        evidence["metrics"]["case_pass_rate"] = (
            0.95 if unavailable == "reliability" and model == "alternate" else 1
        )
        evidence["operational"]["latency_ms_p95"] = (
            50 if ((model == "eligible") == (unavailable != "reliability")) else 100
        )
        contents = json.dumps(profile).encode()
        pin = sha256(contents).hexdigest()
        original.with_name(f"{pin}.json").write_bytes(contents)
        pins[model] = pin

    if unavailable == "duplicate_profiles":
        del pins["strongest"], pins["conditional"]
        for name, manifest, score in (
            ("stale_eligible", "f" * 64, 1.0),
            ("lower_scoring_eligible", available_digest, 0.8),
        ):
            profile = json.loads(original.with_name(f"{pins['eligible']}.json").read_bytes())
            profile["run"]["local_model_digest"] = manifest
            profile["roles"]["planner"]["score"] = score
            contents = json.dumps(profile).encode()
            pin = sha256(contents).hexdigest()
            original.with_name(f"{pin}.json").write_bytes(contents)
            pins[name] = pin

    scheduler.policy = scheduler.policy.model_copy(
        update={"planner_profile_sha256": None, "planner_profile_pool": tuple(pins.values())}
    )
    app.state.settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    if unavailable == "context":
        from app.self_improvement import scheduled_planning

        validate = scheduled_planning.validate_direct_assembly

        def bounded_context(assembly, models):
            if models == ("strongest",):
                raise ValueError("Simulated candidate-specific context limit")
            return validate(assembly, models)

        monkeypatch.setattr(scheduled_planning, "validate_direct_assembly", bounded_context)

    scheduled = await scheduler.tick()
    assert configure_task_actor(app, scheduled.task_id, actor.stable_key) == actor.actor_id
    runtime = app.state.agent_runtime_service
    run_id = RUN_PREFIX + scheduled.task_id
    catalog = []
    catalog_requests = []
    calls = []
    inference = planner_fixture_transport(calls)

    def transport(request):
        if request.method == "GET":
            catalog_requests.append(request.url.path)
            return httpx.Response(200, json={"models": catalog})
        assert json.loads(request.content)["model"] == "eligible"
        response = inference(request)
        return httpx.Response(200, json=response.json() | {"model": "eligible"})

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9", transport=httpx.MockTransport(transport)
    ) as client:
        provider._client = client
        await queue_scheduled_planning(app, scheduler)
        assert runtime.repository.load_run(run_id) is None
        assert "error_code=SCHEDULED_PLANNING_UNAVAILABLE" in caplog.text

        catalog.extend(
            [
                {"name": "strongest", "digest": ("b" if unavailable == "context" else "e") * 64},
                {"name": "eligible", "digest": available_digest},
                {"name": "conditional", "digest": "c" * 64},
                {"name": "alternate", "digest": "d" * 64},
            ]
        )
        catalog_requests.clear()
        await queue_scheduled_planning(app, scheduler)
        queued = runtime.repository.load_run(run_id)
        assert queued.state == "queued"
        request = queued.specification.autonomous_execution
        assert request.model_name == "eligible"
        assert request.planner_profile_sha256 == pins["eligible"]
        if unavailable == "duplicate_profiles":
            # Two installed identities and four qualified pins. The stale,
            # higher-scoring pin cannot win selection.
            assert catalog_requests == ["/api/tags"]

        if drift:
            # The best original candidate now works, but the selected one has
            # changed. There must be no post-approval switch to either backup.
            catalog[0]["digest"] = "b" * 64
            catalog[1]["digest"] = "e" * 64
        await queue_scheduled_planning(app, scheduler)
        assert runtime.repository.load_run(run_id) == queued
        worker = app.state.task_leases.register_worker("pool-fixture", "pool-fixture", 60)
        result = await app.state.autonomous_worker_service.run_once(
            worker.id, task_id=scheduled.task_id
        )

    if drift:
        assert calls == []
        assert result.requestCount == 0
        assert result.failureCode == "scheduled_planner_not_qualified"
    else:
        assert len(calls) == 1
        assert result.stage == "human_review_required"


@pytest.mark.parametrize("invalid", ["duplicate", "too_many", "ambiguous"])
def test_planner_profile_pool_is_explicit_and_bounded(invalid):
    from pydantic import ValidationError

    from app.models.improvement_schedule import ImprovementSchedulePolicy

    pins = [sha256_pin * 64 for sha256_pin in "abcde"]
    updates = {
        "duplicate": {"planner_profile_pool": [pins[0], pins[0]]},
        "too_many": {"planner_profile_pool": pins},
        "ambiguous": {"planner_profile_pool": pins[:2], "planner_profile_sha256": pins[0]},
    }
    with pytest.raises(ValidationError):
        ImprovementSchedulePolicy(**updates[invalid])


@pytest.mark.asyncio
async def test_scheduled_routing_rollover_preserves_review_binding_and_fences_live_run(
    schedule_app, tmp_path, monkeypatch
):
    from pathlib import Path

    import httpx

    from app.autonomous_worker.provisioning import configure_task_actor
    from app.core.errors import DomainError
    from app.db.models import TaskRow
    from app.development_agent import dispatch
    from app.models.domain import Task
    from app.self_improvement import schedule
    from app.self_improvement.scheduled_planning import (
        RUN_PREFIX,
        has_scheduled_review_binding,
        queue_scheduled_planning,
        require_scheduled_planning,
    )

    app, actor, scheduler, policy, _, _ = schedule_app
    provider, profile_file, data = await prepare_planner_fixture(
        app, scheduler, policy, actor, tmp_path
    )
    profile_file.write_bytes(data)
    scheduled = await scheduler.tick()
    assert configure_task_actor(app, scheduled.task_id, actor.stable_key) == actor.actor_id
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        transport=httpx.MockTransport(
            lambda _: httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5:14b-instruct", "digest": "a" * 64}]},
            )
        ),
    ) as client:
        provider._client = client
        await queue_scheduled_planning(app, scheduler)

    run = app.state.agent_runtime_service.repository.load_run(RUN_PREFIX + scheduled.task_id)
    assert run is not None and run.state == "queued"
    initial_schedule_digest = schedule.policy_digest(scheduler.policy)
    initial_development_digest = dispatch.policy_digest()

    original_read = Path.read_text
    routing_file = (
        Path(dispatch.__file__).resolve().parents[1] / "model_qualification/scheduled_routing.py"
    )

    def upgraded(path, *args, **kwargs):
        text = original_read(path, *args, **kwargs)
        return text + "\n# simulated routing revision\n" if path == routing_file else text

    monkeypatch.setattr(Path, "read_text", upgraded)
    assert schedule.policy_digest(scheduler.policy) != initial_schedule_digest
    assert dispatch.policy_digest() != initial_development_digest

    with scheduler.sessions() as session:
        task_row = session.get(TaskRow, scheduled.task_id)
        assert has_scheduled_review_binding(
            session, run.specification, Task.model_validate(task_row.payload)
        )
        with pytest.raises(DomainError) as error:
            require_scheduled_planning(
                session, app.state.settings, app.state.identity_service, run.specification
            )
        assert error.value.code == "SCHEDULED_PLANNING_UNAVAILABLE"


@pytest.mark.asyncio
async def test_coding_profile_pool_shares_manifest_lookup_across_duplicate_pins(
    schedule_app, tmp_path
):
    import json
    from hashlib import sha256

    import httpx

    from app.model_qualification.policy import policy_for
    from app.model_qualification.roles import QualificationRole
    from app.model_qualification.scheduled_routing import ranked_installed_profiles

    app, actor, scheduler, policy, _, _ = schedule_app
    provider, original, data = await prepare_planner_fixture(
        app, scheduler, policy, actor, tmp_path
    )
    base_profile = json.loads(data)
    coding_role = json.loads(json.dumps(base_profile["roles"]["planner"]))
    coding_role["role"] = "coding"
    coding_role["gates"] = [
        {
            "key": gate.key,
            "metric": gate.metric,
            "direction": gate.direction,
            "threshold": gate.threshold,
            "observed": gate.threshold,
            "passed": True,
            "mandatory": gate.mandatory,
            "status": "passed",
            "description": gate.description,
        }
        for gate in policy_for(QualificationRole.CODING).gates
    ]
    base_profile["roles"]["coding"] = coding_role

    pins = {}
    for name, model, manifest, score in (
        ("stale_best", "coder-a", "f" * 64, 1.0),
        ("current_best", "coder-a", "a" * 64, 0.9),
        ("current_lower", "coder-a", "a" * 64, 0.8),
        ("backup", "coder-b", "b" * 64, 0.85),
        ("duplicate", "coder-c", "c" * 64, 1.0),
        ("remote", "coder-d", "d" * 64, 1.0),
        ("invalid", "coder-e", "e" * 64, 1.0),
    ):
        candidate = json.loads(json.dumps(base_profile))
        candidate["model"] = model
        candidate["run"]["local_model_digest"] = manifest
        candidate["roles"]["coding"].update(score=score, qualification="qualified")
        contents = json.dumps(candidate).encode()
        pin = sha256(contents).hexdigest()
        original.with_name(f"{pin}.json").write_bytes(contents)
        pins[name] = pin

    catalog_requests = []

    def transport(request):
        catalog_requests.append(request.url.path)
        return httpx.Response(
            200,
            json={
                "models": [
                    {"name": "coder-a", "digest": "a" * 64},
                    {"name": "coder-b", "digest": "b" * 64},
                    {"name": "coder-c", "digest": "c" * 64},
                    {"name": "coder-c", "digest": "invalid"},
                    {"name": "coder-d", "digest": "d" * 64, "remote_host": "fixture"},
                    {"name": "coder-e", "digest": "invalid"},
                ]
            },
        )

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9", transport=httpx.MockTransport(transport)
    ) as client:
        provider._client = client
        ranked = await ranked_installed_profiles(
            app.state.settings,
            tuple(pins.values()),
            QualificationRole.CODING,
            (provider,),
        )

    assert catalog_requests == ["/api/tags"]
    assert [(pin, profile.model) for pin, profile in ranked] == [
        (pins["current_best"], "coder-a"),
        (pins["backup"], "coder-b"),
    ]


def test_remote_planner_selection_is_explicit_and_exclusive():
    from pydantic import ValidationError

    from app.models.improvement_schedule import ImprovementSchedulePolicy

    policy = ImprovementSchedulePolicy(
        remote_planner_provider="gemini",
        remote_planner_model="gemini-fixture",
        remote_planner_binding_sha256="a" * 64,
        remote_context_authorized=True,
    )
    dumped = policy.model_dump(mode="json")
    assert dumped["remote_planner_provider"] == "gemini"
    assert "remote_planner_provider" not in ImprovementSchedulePolicy().model_dump(mode="json")
    with pytest.raises(ValidationError):
        ImprovementSchedulePolicy(remote_planner_provider="gemini")
    with pytest.raises(ValidationError):
        ImprovementSchedulePolicy(
            planner_profile_sha256="b" * 64,
            remote_planner_provider="gemini",
            remote_planner_model="gemini-fixture",
            remote_planner_binding_sha256="a" * 64,
        )
    with pytest.raises(ValidationError):
        ImprovementSchedulePolicy(remote_context_authorized=True)


def test_remote_planning_context_rejects_local_only_sources():
    from types import SimpleNamespace

    from app.core.errors import DomainError
    from app.model_qualification.scheduled_routing import require_remote_planning_context
    from app.models.improvement_schedule import ImprovementSchedulePolicy

    policy = ImprovementSchedulePolicy(
        remote_planner_provider="gemini",
        remote_planner_model="gemini-fixture",
        remote_planner_binding_sha256="a" * 64,
        remote_context_authorized=True,
    )
    allowed = SimpleNamespace(
        status="completed",
        reviewedArtifactReferences=[],
        researchReferences=[],
        manifest=SimpleNamespace(includedSources=[SimpleNamespace(sourceType="task_request")]),
        report=SimpleNamespace(redactionCount=0),
    )
    assert require_remote_planning_context(allowed, policy) is allowed
    denied = SimpleNamespace(
        status="completed",
        reviewedArtifactReferences=[],
        researchReferences=[],
        manifest=SimpleNamespace(includedSources=[SimpleNamespace(sourceType="repository_file")]),
        report=SimpleNamespace(redactionCount=1),
    )
    with pytest.raises(DomainError) as error:
        require_remote_planning_context(denied, policy)
    assert error.value.code == "SCHEDULED_PLANNING_UNAVAILABLE"
    unauthorized = policy.model_copy(update={"remote_context_authorized": False})
    with pytest.raises(DomainError):
        require_remote_planning_context(allowed, unauthorized)


def test_planner_and_coder_execution_modes_are_independently_selectable():
    from app.development_agent.config import DevelopmentProviderSettings
    from app.models.improvement_schedule import ImprovementSchedulePolicy

    local_planner = ImprovementSchedulePolicy(planner_profile_sha256="a" * 64)
    remote_planner = ImprovementSchedulePolicy(
        remote_planner_provider="gemini",
        remote_planner_model="vendor/planner:free",
        remote_planner_binding_sha256="b" * 64,
        remote_context_authorized=True,
    )
    local_coder = DevelopmentProviderSettings(
        enabled=True, provider="local", model="coder", local_provider="ollama"
    )
    remote_coder = DevelopmentProviderSettings(
        enabled=True,
        provider="verified",
        model="vendor/coder:free",
        hosted_provider="gemini",
    )
    assert local_planner.remote_planner_binding_sha256 is None
    assert remote_planner.planner_profile_sha256 is None
    assert local_coder.provider == "local" and remote_coder.provider == "verified"
    # Mixed pairs remain independently configurable.
    assert local_planner.queue_planning is False
    assert remote_coder.hosted_provider == "gemini"
    assert local_coder.coding_profile_pool == ()


@pytest.mark.asyncio
async def test_planning_page_applies_limit_after_distinct_receipts_and_handled_runs(
    schedule_app, tmp_path
):
    from sqlalchemy import select

    from app.autonomous_worker.provisioning import configure_task_actor
    from app.db.models import AgentRuntimeRunRow, TaskRow
    from app.self_improvement.repository import ImprovementRecordRow
    from app.self_improvement.schedule import REFILL, RESULT, policy_digest
    from app.self_improvement.scheduled_planning import (
        RUN_PREFIX,
        _candidates,
        queue_scheduled_planning,
    )

    app, actor, scheduler, policy, _, _ = schedule_app
    _, profile_file, data = await prepare_planner_fixture(app, scheduler, policy, actor, tmp_path)
    profile_file.write_bytes(data)
    result = await scheduler.tick(datetime.now(UTC))
    assert configure_task_actor(app, result.task_id, actor.stable_key) == actor.actor_id
    await queue_scheduled_planning(app, scheduler)
    expected = policy_digest(scheduler.policy)
    with scheduler.sessions() as session:
        first = session.get(TaskRow, result.task_id)
        run = session.get(AgentRuntimeRunRow, RUN_PREFIX + first.id)
        assert run.state == "queued"
        # Only the local selection query sees these additional fixture rows.
        # Roll back without dispatching synthetic work.
        first.status = "queued"
        receipt = session.scalar(
            select(ImprovementRecordRow).where(
                ImprovementRecordRow.kind == RESULT,
                ImprovementRecordRow.payload["task_id"].as_string() == first.id,
            )
        )
        assert receipt is not None
        another = TaskRow(**{c.name: getattr(first, c.name) for c in TaskRow.__table__.columns})
        another.id = "planning-page-next"
        another.created_at = first.created_at + timedelta(seconds=1)
        session.add(another)
        for i, task in enumerate((first, another, another)):
            session.add(
                ImprovementRecordRow(
                    id=str(i + 1) * 64,
                    kind=REFILL,
                    baseline_id=receipt.baseline_id,
                    created_at=receipt.created_at,
                    payload={"selection": {"entry": {"task_id": task.id}}},
                )
            )
        session.flush()
        page = _candidates(expected).order_by(TaskRow.created_at, TaskRow.id)
        assert session.scalars(page.limit(1)).all() == [another]
        assert session.scalars(page.limit(2)).all() == [another]
        assert not session.scalars(_candidates("0" * 64)).all()
        run.state = "created"
        session.flush()
        assert session.scalars(page.limit(2)).all() == [first, another]
        another.status = "completed"
        session.flush()
        assert session.scalars(page).all() == [first]
        session.rollback()


@pytest.mark.asyncio
async def test_scheduled_samples_yield_without_moving_the_broker(schedule_app, monkeypatch):
    import asyncio
    from threading import get_ident

    app, _, scheduler, _, _, _ = schedule_app
    owner = get_ident()
    samples = []
    broker_threads = []
    emit = app.state.broker.emit
    loop = asyncio.get_running_loop()

    def sample():
        samples.append(get_ident())
        return True

    async def publish(*args, **kwargs):
        assert asyncio.get_running_loop() is loop
        broker_threads.append(get_ident())
        return await emit(*args, **kwargs)

    monkeypatch.setattr(app.state.broker, "emit", publish)
    scheduler.resources = sample
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    assert (await scheduler.tick(now)).outcome == "selected"
    assert broker_threads == [owner]
    # Only native task emission and final receipt touch the API's mutable
    # repository cache. Preserve every resource sample at write boundaries.
    assert len(samples) >= 7
    assert samples.count(owner) <= 2
    samples.clear()
    assert (await scheduler.tick(now)).outcome == "selected"
    assert samples and owner not in samples


@pytest.mark.asyncio
@pytest.mark.parametrize("during", ["capture", "analysis"])
async def test_cancelling_blocked_schedule_drains_before_abandon(schedule_app, monkeypatch, during):
    import asyncio
    from threading import Event, get_ident

    from sqlalchemy import select

    from app.db.models import IdempotencyRecordRow
    from app.self_improvement.repository import ImprovementRecordRow

    app, _, scheduler, _, _, _ = schedule_app
    owner = get_ident()
    loop = asyncio.get_running_loop()
    reached = asyncio.Event()
    unblock = Event()
    exited = Event()
    original = scheduler.analyzer.repository.save_analysis
    in_analysis = False

    def intercept(*args, **kwargs):
        nonlocal in_analysis
        in_analysis = True
        return original(*args, **kwargs)

    def sample():
        if not exited.is_set() and (during == "capture" or in_analysis):
            loop.call_soon_threadsafe(reached.set)
            if owner == get_ident():
                return False
            try:
                assert unblock.wait(10)
            finally:
                exited.set()
        return True

    monkeypatch.setattr(scheduler.analyzer.repository, "save_analysis", intercept)
    scheduler.resources = sample
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    pending = asyncio.create_task(scheduler.tick(now))
    try:
        await asyncio.wait_for(reached.wait(), 10)
        for _ in range(2):
            pending.cancel()
            await asyncio.sleep(0)
            assert not pending.done()
    finally:
        unblock.set()
        await asyncio.gather(pending, return_exceptions=True)
    assert pending.cancelled() and exited.is_set()
    with app.state.repository.session_factory() as session:
        assert not session.scalars(
            select(IdempotencyRecordRow).where(IdempotencyRecordRow.response_status == 0)
        ).all()
        kinds = [row.kind for row in session.scalars(select(ImprovementRecordRow))]
        assert kinds.count("analysis") == 1
        assert "schedule_result" not in kinds
        assert ("schedule_capture" in kinds) == (during == "analysis")
    assert scheduler.backlog.backlog.entries() == []
    assert (await scheduler.tick(now)).outcome == "selected"


@pytest.mark.asyncio
async def test_planning_denied_before_catalog_and_context(
    schedule_app, tmp_path, monkeypatch, caplog
):
    from threading import get_ident

    from app.self_improvement import scheduled_planning as planning

    app, actor, scheduler, policy, _, _ = schedule_app
    _, profile_path, data = await prepare_planner_fixture(app, scheduler, policy, actor, tmp_path)
    profile_path.write_bytes(data)
    scheduler.policy = scheduler.policy.model_copy(
        update={
            "planner_profile_pool": (scheduler.policy.planner_profile_sha256,),
            "planner_profile_sha256": None,
        }
    )
    app.state.settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    selected = await scheduler.tick(datetime.now(UTC))
    assert selected.task_id
    owner = get_ident()
    samples = []

    def sample():
        samples.append(get_ident())
        return True

    scheduler.resources = sample

    async def denied(*args):
        pytest.fail("ranked an installed model without task permission")

    monkeypatch.setattr(planning, "ranked_installed_planners", denied)
    monkeypatch.setattr(
        app.state.context_assembler,
        "assemble",
        lambda *a, **k: pytest.fail("read context without task permission"),
    )
    await planning.queue_scheduled_planning(app, scheduler)
    assert "runtime_permission_denied" in caplog.text
    assert "permission=runtime.create" in caplog.text
    assert samples and owner not in samples
    assert (
        app.state.agent_runtime_service.repository.load_run(planning.RUN_PREFIX + selected.task_id)
        is None
    )


@pytest.mark.asyncio
async def test_explicit_hosted_planner_defers_before_context_when_free_route_is_unavailable(
    schedule_app, tmp_path, monkeypatch, caplog
):
    from types import SimpleNamespace

    from app.autonomous_worker.provisioning import configure_task_actor
    from app.self_improvement import scheduled_planning as planning

    app, actor, scheduler, policy, _, _ = schedule_app
    await prepare_planner_fixture(app, scheduler, policy, actor, tmp_path)
    scheduler.policy = scheduler.policy.model_copy(
        update={
            "planner_profile_sha256": None,
            "remote_planner_provider": "groq",
            "remote_planner_model": "openai/gpt-oss-120b",
            "remote_planner_binding_sha256": "a" * 64,
            "remote_context_authorized": True,
        }
    )
    settings = app.state.settings
    settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    settings.model_execution_mode = "free_only"
    settings.model_verified_cloud_enabled = True
    selected = await scheduler.tick(datetime.now(UTC))
    assert selected.task_id is not None
    configure_task_actor(app, selected.task_id, actor.stable_key)

    checked = []

    def free_eligible(model):
        checked.append(model)
        return False

    monkeypatch.setattr(
        planning,
        "load_qualified_remote_planner",
        lambda *_: (
            None,
            SimpleNamespace(model=scheduler.policy.remote_planner_model),
            SimpleNamespace(free_eligible=free_eligible),
        ),
    )
    monkeypatch.setattr(
        planning, "load_qualified_planner", lambda *_: pytest.fail("selected a local fallback")
    )
    monkeypatch.setattr(
        app.state.context_assembler, "assemble", lambda *_: pytest.fail("assembled context")
    )
    await planning.queue_scheduled_planning(app, scheduler)
    assert checked == ["openai/gpt-oss-120b"]
    assert "reason=free_route_unavailable" in caplog.text
    assert (
        app.state.agent_runtime_service.repository.load_run(planning.RUN_PREFIX + selected.task_id)
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("expired", ["improvement_schedule", "improvement_backlog", "claim"])
@pytest.mark.parametrize("point", ["sample", "admit"])
async def test_scheduled_admission_expiry_during_last_sample(
    schedule_app, monkeypatch, expired, point
):
    from sqlalchemy import select

    from app.core.errors import DomainError
    from app.db.models import AgentPermissionAssignmentRow
    from app.identity import service as identity
    from app.self_improvement import schedule

    app, actor, scheduler, _, _, _ = schedule_app
    future = datetime.now(UTC) + timedelta(minutes=10)
    if expired != "claim":
        with scheduler.sessions.begin() as session:
            assignment = session.scalar(
                select(AgentPermissionAssignmentRow).where(
                    AgentPermissionAssignmentRow.agent_id == actor.actor_id,
                    AgentPermissionAssignmentRow.resource_id == expired,
                )
            )
            assert assignment
            assignment.expires_at = future
    original = app.state.broker.emit
    crossed = False

    def sample():
        nonlocal crossed
        crossed = True
        if expired == "claim":

            class Clock(datetime):
                @classmethod
                def now(cls, tz=None):
                    return future

            monkeypatch.setattr(schedule, "datetime", Clock)
        else:
            monkeypatch.setattr(identity, "now", lambda: future)
        return True

    async def emit(*args, **kwargs):
        scheduler.resources = sample
        return await original(*args, **kwargs)

    if point == "admit":
        original_admit = scheduler.backlog.backlog.admit_in_session

        def delayed_admit(*args, **kwargs):
            result = original_admit(*args, **kwargs)
            sample()
            return result

        monkeypatch.setattr(scheduler.backlog.backlog, "admit_in_session", delayed_admit)
    else:
        monkeypatch.setattr(app.state.broker, "emit", emit)
    with pytest.raises(DomainError) as denied:
        await scheduler.tick(datetime.now(UTC))
    assert crossed
    assert (
        denied.value.code
        == {
            "claim": "IMPROVEMENT_SCHEDULE_LEASE_LOST",
            "improvement_schedule": "IMPROVEMENT_SCHEDULE_PERMISSION_DENIED",
            "improvement_backlog": "IMPROVEMENT_BACKLOG_PERMISSION_DENIED",
        }[expired]
    )
    assert scheduler.backlog.backlog.entries() == []


@pytest.mark.asyncio
async def test_refill_cancel_during_final_capacity_walk(schedule_app, monkeypatch):
    import asyncio
    from threading import Event

    from sqlalchemy import select

    from app.self_improvement.repository import ImprovementRecordRow
    from app.self_improvement.schedule import REFILL_INTENT

    app, _, scheduler, _, _ = configure_refill(schedule_app)
    now = datetime.now(UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    release = Event()
    original = scheduler.backlog.backlog.active_scopes_in_session

    def capacity(session):
        value = original(session)
        loop.call_soon_threadsafe(entered.set)
        assert release.wait(10)
        return value

    monkeypatch.setattr(scheduler.backlog.backlog, "active_scopes_in_session", capacity)
    pending = asyncio.create_task(scheduler.tick(now))
    try:
        await asyncio.wait_for(entered.wait(), 10)
        pending.cancel()
        await asyncio.sleep(0)
    finally:
        release.set()
        await asyncio.gather(pending, return_exceptions=True)
    assert pending.cancelled()
    with scheduler.sessions() as session:
        assert (
            session.scalar(
                select(ImprovementRecordRow).where(ImprovementRecordRow.kind == REFILL_INTENT)
            )
            is None
        )
    assert len(scheduler.backlog.backlog.entries()) == 1


@pytest.mark.asyncio
async def test_schedule_stage_drains_even_if_all_its_tasks_are_cancelled():
    import asyncio
    from contextvars import ContextVar
    from threading import Event

    from app.self_improvement.schedule import schedule_stage

    loop = asyncio.get_running_loop()
    before = asyncio.all_tasks()
    entered = asyncio.Event()
    release = Event()
    finished = asyncio.Event()
    context = ContextVar("request_marker")
    context.set("retained")

    def wait():
        assert context.get() == "retained"
        loop.call_soon_threadsafe(entered.set)
        try:
            assert release.wait(10)
        finally:
            loop.call_soon_threadsafe(finished.set)

    pending = asyncio.create_task(schedule_stage(wait))
    try:
        await asyncio.wait_for(entered.wait(), 10)
        for task in asyncio.all_tasks() - before:
            task.cancel()
        done, _ = await asyncio.wait({pending}, timeout=0.05)
        assert not done
    finally:
        release.set()
        await asyncio.gather(pending, return_exceptions=True)
        await asyncio.wait_for(finished.wait(), 10)
    assert pending.cancelled()


@pytest.mark.asyncio
async def test_scheduled_context_never_replays_old_team_after_reselection(
    schedule_app, tmp_path, monkeypatch
):
    from app.autonomous_worker.provisioning import configure_task_actor
    from app.db.models import TaskRow
    from app.models.domain import Task
    from app.models.team_selection import TeamSelectionRecord
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, actor, scheduler, policy, _, _ = schedule_app
    _, profile, data = await prepare_planner_fixture(app, scheduler, policy, actor, tmp_path)
    profile.write_bytes(data)
    now = datetime.now(UTC)
    selected = await scheduler.tick(now)
    task_id = selected.task_id
    configure_task_actor(app, task_id, actor.stable_key)

    def commit_selection(selection, status, agents):
        with scheduler.sessions.begin() as session:
            row = session.get(TaskRow, task_id)
            task = Task.model_validate(row.payload)
            task.teamSelection = TeamSelectionRecord(
                selectionId=selection,
                taskId=task_id,
                status=status,
                selectedAgentIds=agents,
                workforceFingerprint="f" * 64,
                createdAt=now,
                updatedAt=now,
            )
            task.assignedAgentIds = agents
            row.payload = task.model_dump(mode="json")

    commit_selection("first", "completed", [actor.actor_id])
    original = app.state.context_assembler.assemble

    def reselect(*args, **kwargs):
        assembly = original(*args, **kwargs)
        commit_selection("second", "blocked_missing_capability", [])
        return assembly

    monkeypatch.setattr(app.state.context_assembler, "assemble", reselect)
    await queue_scheduled_planning(app, scheduler)
    with scheduler.sessions() as session:
        task = Task.model_validate(session.get(TaskRow, task_id).payload)
        assert task.teamSelection.selectionId == "second" and not task.assignedAgentIds
    run = app.state.agent_runtime_service.repository.load_run(RUN_PREFIX + task_id)
    assert run is None


@pytest.mark.asyncio
async def test_schedule_expiry_in_final_refill_validation(schedule_app, monkeypatch):
    from sqlalchemy import select

    from app.core.errors import DomainError
    from app.self_improvement import schedule
    from app.self_improvement.repository import ImprovementRecordRow

    app, _, scheduler, _, _ = configure_refill(schedule_app)
    now = datetime.now(UTC)
    first = await scheduler.tick(now)
    finish_scheduled_task(app, first.task_id)
    original = scheduler.validate_refill
    crossed = False

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now + timedelta(minutes=10)

    def delayed(*args, **kwargs):
        nonlocal crossed
        result = original(*args, **kwargs)
        if kwargs.get("stored") is False:
            crossed = True
            monkeypatch.setattr(schedule, "datetime", Clock)
        return result

    monkeypatch.setattr(scheduler, "validate_refill", delayed)
    with pytest.raises(DomainError) as denied:
        await scheduler.tick(now)
    assert crossed
    assert denied.value.code == "IMPROVEMENT_SCHEDULE_LEASE_LOST"
    with scheduler.sessions() as session:
        assert (
            session.scalar(
                select(ImprovementRecordRow).where(ImprovementRecordRow.kind == schedule.REFILL)
            )
            is None
        )
    assert len(scheduler.backlog.backlog.entries()) == 2
    monkeypatch.setattr(scheduler, "validate_refill", original)
    monkeypatch.setattr(schedule, "datetime", datetime)
    recovered = await scheduler.tick(now)
    assert recovered.task_id and recovered.task_id != first.task_id
    assert len(scheduler.backlog.backlog.entries()) == 2


async def standing_fixture(schedule_app, tmp_path):
    from app.agent_runtime.authorization import RUNTIME_PERMISSION_KEYS
    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
    from app.self_improvement.local_authority import PERMISSION

    app, actor, scheduler, policy, *_ = schedule_app
    identity = app.state.identity_service
    provider, path, data = await prepare_planner_fixture(app, scheduler, policy, actor, tmp_path)
    path.write_bytes(data)
    definitions = {}
    for key in sorted(set(RUNTIME_PERMISSION_KEYS.values()) | {PERMISSION}):
        definitions[key] = identity.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key=key,
                display_name=key,
                resource_type="administrative_function" if key == PERMISSION else "task",
                action=key.split(".")[1],
            ),
        ).id
    grant = AssignPermissionRequest(
        permission_id=definitions[PERMISSION],
        effect="allow",
        resource_type="administrative_function",
        resource_id=scheduler.policy.planner_profile_sha256,
        expires_at=datetime.now(UTC) + timedelta(days=7),
    )
    row = identity.assign_permission(actor.actor_id, grant)
    scheduler.policy = scheduler.policy.model_copy(
        update={"maximum_admissions_per_cycle": 1, "local_runtime_assignment_id": row.id}
    )
    app.state.settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    return app, actor, scheduler, provider, definitions, grant


def _check_local_hold_limit(scheduler, db, monkeypatch):
    from app.self_improvement import local_authority

    # Keep the real reviewed plan and live permission. Add one previously held
    # admission and enough denied entries to straddle the combined ceiling.
    monkeypatch.setattr(local_authority, "_held_legacy_task", lambda *args: 1)
    for total in (7, 8, 9):
        with monkeypatch.context() as counts:
            counts.setattr(local_authority, "waiting", lambda *a, n=total, **kw: (n - 2, None))
            counts.setattr(
                scheduler.backlog.backlog,
                "active_scopes_in_session",
                lambda db, n=total: (n, set()),
            )
            capacity = scheduler.admission_capacity(db)
            assert capacity.work_slots_used == max(0, total - 8)
            assert capacity.blocker == (None if total < 8 else "work_limit")


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["run", "deny", "suspend", "edit", "hosted", "wrong_pin"])
async def test_standing_local_schedule_is_internal_and_revocable(
    schedule_app, tmp_path, change, monkeypatch
):
    import httpx

    from app.agent_runtime.errors import RuntimePermissionDeniedError
    from app.db.models import TaskRow
    from app.models.identity import AssignPermissionRequest
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, actor, scheduler, provider, definitions, grant = await standing_fixture(
        schedule_app, tmp_path
    )
    runtime = app.state.agent_runtime_service
    identity = app.state.identity_service
    selected = await scheduler.tick(datetime.now(UTC))
    task_id = selected.task_id
    await queue_scheduled_planning(app, scheduler)
    run_id = RUN_PREFIX + task_id
    assert runtime.repository.load_run(run_id).state == "queued"
    with pytest.raises(RuntimePermissionDeniedError):
        runtime.read_run_authorized(run_id, actor)
    worker = app.state.task_leases.register_worker("local", "local", 60)
    assert app.state.task_leases.acquire_task(worker.id, task_id=task_id) is None
    if change == "deny":
        identity.assign_permission(
            actor.actor_id,
            AssignPermissionRequest(
                permission_id=definitions["runtime.checkpoint"],
                effect="deny",
                resource_type="task",
                resource_id=task_id,
            ),
        )
        with scheduler.sessions() as db:
            assert scheduler.admission_capacity(db).work_slots_used == 0
    if change == "suspend":
        identity.assign_permission(actor.actor_id, grant.model_copy(update={"effect": "deny"}))
    if change == "edit":
        with scheduler.sessions.begin() as db:
            task = db.get(TaskRow, task_id)
            task.payload = task.payload | {"request": "edited"}
    if change == "hosted":
        app.state.settings.model_execution_mode = "free_only"
    if change == "wrong_pin":
        app.state.settings.improvement_schedule_json = scheduler.policy.model_copy(
            update={"planner_profile_sha256": "e" * 64}
        ).model_dump_json()
    calls = []
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        transport=httpx.MockTransport(planner_fixture_transport(calls)),
    ) as client:
        provider._client = client
        result = await app.state.autonomous_worker_service.run_once(worker.id, task_id=task_id)
    if change == "run":
        assert len(calls) == 1 and result.stage == "human_review_required"
        with scheduler.sessions() as db:
            assert scheduler.admission_capacity(db).work_slots_used == 0
            _check_local_hold_limit(scheduler, db, monkeypatch)
    else:
        assert not calls and result is None
        assert runtime.repository.load_run(run_id).state == "queued"


@pytest.mark.asyncio
@pytest.mark.parametrize("revoked", [False, True])
@pytest.mark.parametrize("before", ["created", "queued"])
async def test_cancelled_local_admission_rechecks_grant_without_dispatch(
    schedule_app, tmp_path, revoked, before, monkeypatch
):
    import httpx

    from app.autonomous_worker.service import AutonomousWorkerService
    from app.db.models import AgentPermissionAssignmentRow, TaskLeaseRow
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, _, scheduler, provider, *_ = await standing_fixture(schedule_app, tmp_path)
    task_id = (await scheduler.tick(datetime.now(UTC))).task_id
    service = app.state.autonomous_worker_service
    if before == "created":
        from app.models.agent_runtime import QueueAgentRunCommand

        handle = service.runtime.handle_authorized

        def interrupt(command, *args, **kwargs):
            if isinstance(command, QueueAgentRunCommand):
                raise RuntimeError("interrupted before queue")
            return handle(command, *args, **kwargs)

        with monkeypatch.context() as crash:
            crash.setattr(service.runtime, "handle_authorized", interrupt)
            with pytest.raises(RuntimeError, match="interrupted before queue"):
                await queue_scheduled_planning(app, scheduler)
    else:
        await queue_scheduled_planning(app, scheduler)
    run_id = RUN_PREFIX + task_id
    runtime = service.runtime.repository
    worker = service.task_leases.register_worker("local", "local", 60)
    assert runtime.load_run(run_id).state == before
    if revoked:
        with scheduler.sessions.begin() as db:
            row = db.get(AgentPermissionAssignmentRow, scheduler.policy.local_runtime_assignment_id)
            row.revoked_at = datetime.now(UTC)
    service.task_leases.cancel_task(task_id)
    calls = []
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        transport=httpx.MockTransport(planner_fixture_transport(calls)),
    ) as client:
        provider._client = client
        events = None
        for _ in range(2):
            restarted = AutonomousWorkerService(
                settings=service.settings,
                executions=service.executions,
                task_leases=service.task_leases,
                runtime=service.runtime,
                router=service.router,
                context_access=service.context_access,
            )
            assert await restarted.run_once(worker.id) is None
            assert runtime.load_run(run_id).state == (before if revoked else "cancelled")
            if events is not None:
                assert runtime.list_events(run_id) == events
            events = runtime.list_events(run_id)
    assert events
    assert sum(e.event_type == "run_cancelled" for e in events) == int(not revoked)
    assert not calls and service.executions.get_by_run(run_id) is None
    with scheduler.sessions() as db:
        assert db.get(TaskLeaseRow, task_id) is None


@pytest.mark.asyncio
async def test_expired_local_grant_yields_after_explicit_rotation_without_rebinding(
    schedule_app, tmp_path, monkeypatch
):
    from app.db.models import AgentPermissionAssignmentRow
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, actor, scheduler, _, _, grant = await standing_fixture(schedule_app, tmp_path)
    selected = await scheduler.tick(datetime.now(UTC))
    with scheduler.sessions.begin() as db:
        row = db.get(AgentPermissionAssignmentRow, scheduler.policy.local_runtime_assignment_id)
        row.starts_at = datetime.now(UTC) - timedelta(days=2)
        row.expires_at = datetime.now(UTC) - timedelta(days=1)
    await queue_scheduled_planning(app, scheduler)
    assert (
        app.state.agent_runtime_service.repository.load_run(RUN_PREFIX + selected.task_id) is None
    )
    new = app.state.identity_service.assign_permission(actor.actor_id, grant)
    scheduler.policy = scheduler.policy.model_copy(update={"local_runtime_assignment_id": new.id})
    app.state.settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    with scheduler.sessions() as db:
        assert scheduler.admission_capacity(db).work_slots_used == 0
    await queue_scheduled_planning(app, scheduler)
    assert (
        app.state.agent_runtime_service.repository.load_run(RUN_PREFIX + selected.task_id) is None
    )


@pytest.mark.asyncio
async def test_local_schedule_expiry_after_final_admission_reads_rolls_back(
    schedule_app, tmp_path, monkeypatch
):
    from sqlalchemy import select

    from app.core.errors import DomainError
    from app.db.models import AgentPermissionAssignmentRow, TaskRow
    from app.identity import service as identity
    from app.self_improvement.local_authority import KIND
    from app.self_improvement.repository import ImprovementRecordRow
    from app.self_improvement.schedule import ImprovementScheduler

    _, _, scheduler, *_ = await standing_fixture(schedule_app, tmp_path)
    future = datetime.now(UTC) + timedelta(minutes=10)
    with scheduler.sessions.begin() as db:
        grant = db.get(AgentPermissionAssignmentRow, scheduler.policy.local_runtime_assignment_id)
        grant.expires_at = future
        tasks = set(db.scalars(select(TaskRow.id)))
    finalize = ImprovementScheduler._final_authorize
    crossed = []

    def expire_after_checks(*args, **kwargs):
        finalize(*args, **kwargs)
        crossed.append(True)
        monkeypatch.setattr(identity, "now", lambda: future)

    monkeypatch.setattr(ImprovementScheduler, "_final_authorize", expire_after_checks)
    with pytest.raises(DomainError) as exc:
        await scheduler.tick(datetime.now(UTC))
    assert crossed and exc.value.code == "SCHEDULE_LOCAL_GRANT_REQUIRED"
    assert not scheduler.backlog.backlog.entries()
    with scheduler.sessions() as db:
        assert set(db.scalars(select(TaskRow.id))) == tasks
        assert (
            db.scalar(select(ImprovementRecordRow.id).where(ImprovementRecordRow.kind == KIND))
            is None
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "boundary,interruption",
    [
        (boundary, change)
        for boundary in ("prepare", "record_call_started", "renew_lease", "persist_result")
        for change in ("deny", "expired", "revoked", "cancel", "lost_lease", "rebound", "stop")
    ]
    + [("renew_lease", "live"), ("reclaim_uncommitted", "deny")],
)
async def test_local_schedule_rechecks_at_execution_write(
    schedule_app, tmp_path, monkeypatch, boundary, interruption
):
    import asyncio
    from contextlib import contextmanager

    import httpx
    from sqlalchemy import select

    from app.autonomous_worker.errors import AutonomousWorkerError
    from app.db.models import (
        AgentPermissionAssignmentRow,
        AuditEventRow,
        OutboxEventRow,
        SystemStateRow,
        TaskLeaseRow,
    )
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, actor, scheduler, provider, _, grant = await standing_fixture(schedule_app, tmp_path)
    task_id = (await scheduler.tick(datetime.now(UTC))).task_id
    await queue_scheduled_planning(app, scheduler)
    run_id = RUN_PREFIX + task_id
    worker = app.state.task_leases.register_worker("dispatch", "dispatch", 60)
    service = app.state.autonomous_worker_service
    repository = service.executions
    renewal = boundary == "renew_lease"
    gate = app.state.task_leases if renewal else repository
    original = getattr(gate, boundary)
    write = gate._write
    sent_request = asyncio.Event()
    if renewal:
        app.state.settings.autonomous_worker_heartbeat_interval_seconds = 1
        heartbeat = service._lease_heartbeat

        async def after_send(*args, **kwargs):
            await sent_request.wait()
            await heartbeat(*args, **kwargs)

        monkeypatch.setattr(service, "_lease_heartbeat", after_send)
    attempted = asyncio.Event()
    calls = []
    intervened = []

    @contextmanager
    def competing_write():
        # Model the previous writer committing after the service's final
        # live check but before the worker transaction acquires its lock.
        if not intervened:
            intervened.append(interruption)
            if interruption == "deny":
                app.state.identity_service.assign_permission(
                    actor.actor_id, grant.model_copy(update={"effect": "deny"})
                )
            elif interruption == "revoked":
                with scheduler.sessions.begin() as db:
                    row = db.get(
                        AgentPermissionAssignmentRow, scheduler.policy.local_runtime_assignment_id
                    )
                    row.revoked_at = datetime.now(UTC)
            elif interruption == "stop":
                with scheduler.sessions.begin() as db:
                    db.get(SystemStateRow, 1).emergency_stop = True
            elif interruption == "cancel":
                app.state.task_leases.cancel_task(task_id)
            elif interruption == "rebound":
                app.state.settings.improvement_schedule_json = scheduler.policy.model_copy(
                    update={"planner_profile_sha256": "e" * 64}
                ).model_dump_json()
            elif interruption != "live":
                with scheduler.sessions.begin() as db:
                    if interruption == "expired":
                        row = db.get(
                            AgentPermissionAssignmentRow,
                            scheduler.policy.local_runtime_assignment_id,
                        )
                        row.starts_at = datetime.now(UTC) - timedelta(days=2)
                        row.expires_at = datetime.now(UTC) - timedelta(days=1)
                    else:
                        lease = db.get(TaskLeaseRow, task_id)
                        lease.expires_at = datetime.now(UTC) - timedelta(microseconds=1)
        with write() as db:
            yield db

    def competing_operation(*args, **kwargs):
        try:
            with monkeypatch.context() as race:
                race.setattr(gate, "_write", competing_write)
                return original(*args, **kwargs)
        finally:
            attempted.set()

    respond = planner_fixture_transport(calls)

    async def transport(request):
        result = respond(request)
        if renewal and request.method == "POST":
            sent_request.set()
            await asyncio.wait_for(attempted.wait(), timeout=15)
        return result

    interrupted = None
    if boundary == "reclaim_uncommitted":

        async def crash(**kwargs):
            raise RuntimeError("prepared")

        with monkeypatch.context() as fault:
            fault.setattr(service, "_call_and_validate", crash)
            with pytest.raises(RuntimeError, match="prepared"):
                await service.run_once(worker.id, task_id=task_id)
        interrupted = repository.get_by_run(run_id)
        with scheduler.sessions.begin() as db:
            db.get(TaskLeaseRow, task_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        assert app.state.task_leases.recover_expired_leases() == 1
        worker = app.state.task_leases.register_worker("replacement", "replacement", 60)
    monkeypatch.setattr(gate, boundary, competing_operation)
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        transport=httpx.MockTransport(transport),
    ) as client:
        provider._client = client
        try:
            result = await service.run_once(worker.id, task_id=task_id)
        except AutonomousWorkerError as exc:
            assert exc.code in {
                "EXECUTION_AUTHORIZATION_REVOKED",
                "EXECUTION_EMERGENCY_STOPPED",
                "EXECUTION_LEASE_LOST",
                "EXECUTION_CANCELLED",
                "RUNTIME_EXECUTION_NOT_ELIGIBLE",
            }
        else:
            if interruption == "live":
                assert result.resultHash and result.stage == "human_review_required"
            else:
                assert result is None
    assert intervened == [interruption]
    sent = boundary in {"renew_lease", "persist_result"}
    row = repository.get_by_run(run_id)
    if interrupted is not None:
        assert row == interrupted
    assert len(calls) == int(sent)
    if boundary == "prepare":
        assert row is None
    else:
        assert row.requestCount == int(sent)
        assert (row.resultHash is not None) == (interruption == "live")
    with scheduler.sessions() as db:
        for cls in (AuditEventRow, OutboxEventRow):
            prepared = db.scalar(select(cls.id).where(cls.event_type == "model.request.prepared"))
            assert (prepared is None) == (boundary == "prepare")
            assert (
                db.scalar(select(cls.id).where(cls.event_type == "model.execution.recovered"))
                is None
            )
            for event in ("model.result.persisted", "task.lease.renewed"):
                committed = db.scalar(select(cls.id).where(cls.event_type == event))
                assert (committed is not None) == (interruption == "live")
            started = db.scalar(select(cls.id).where(cls.event_type == "model.call.started"))
            assert (started is not None) == sent


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["timeout", "unavailable", "malformed"])
async def test_local_schedule_records_one_failed_request_without_replay(
    schedule_app, tmp_path, failure
):
    import httpx
    from sqlalchemy import select

    from app.db.models import AuditEventRow, OutboxEventRow, TaskLeaseRow
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, _, scheduler, provider, *_ = await standing_fixture(schedule_app, tmp_path)
    task_id = (await scheduler.tick(datetime.now(UTC))).task_id
    await queue_scheduled_planning(app, scheduler)
    worker = app.state.task_leases.register_worker("unavailable", "unavailable", 60)
    service = app.state.autonomous_worker_service
    calls = []
    respond = planner_fixture_transport(calls)

    def transport(request):
        reply = respond(request)
        if request.method == "GET":
            return reply
        if failure == "timeout":
            raise httpx.ReadTimeout("provider timeout", request=request)
        return httpx.Response(503 if failure == "unavailable" else 200, json={})

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9", transport=httpx.MockTransport(transport)
    ) as client:
        provider._client = client
        result = await service.run_once(worker.id, task_id=task_id)
        assert await service.run_once(worker.id, task_id=task_id) is None
    assert result.stage == "human_review_required"
    assert len(calls) == result.requestCount == 1
    assert result.resultHash is None
    with scheduler.sessions() as db:
        assert scheduler.admission_capacity(db).work_slots_used == 0
    assert (
        result.failureCode
        == {
            "timeout": "model_execution_timeout",
            "unavailable": "no_local_provider_available",
            "malformed": "model_output_invalid",
        }[failure]
    )
    assert app.state.task_leases.task_status(task_id) == "under_review"
    assert (
        app.state.agent_runtime_service.repository.load_run(RUN_PREFIX + task_id).state == "paused"
    )
    with scheduler.sessions() as db:
        assert db.get(TaskLeaseRow, task_id) is None
        for cls in (AuditEventRow, OutboxEventRow):
            assert sorted(
                db.scalars(select(cls.event_type).where(cls.event_type.like("model.call.%")))
            ) == ["model.call.failed", "model.call.started"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "gap",
    [
        "prepared",
        "sent",
        "persisted",
        "saved",
        "checkpointed",
        "requesting",
        "confirming",
        "paused",
    ],
)
async def test_local_schedule_restart_preserves_attempt_and_review_position(
    schedule_app, tmp_path, monkeypatch, gap
):
    import asyncio

    import httpx

    from app.autonomous_worker.errors import AutonomousWorkerError
    from app.db.models import TaskLeaseRow
    from app.result_review.provisioning import configure_result_reviewer
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, _, scheduler, provider, *_ = await standing_fixture(schedule_app, tmp_path)
    task_id = (await scheduler.tick(datetime.now(UTC))).task_id
    await queue_scheduled_planning(app, scheduler)
    run_id = RUN_PREFIX + task_id
    service = app.state.autonomous_worker_service
    runtime = service.runtime.repository
    leases = service.task_leases
    old = leases.register_worker("initial", "initial", 60)
    new = leases.register_worker("new", "new", 60)
    calls = []
    respond = planner_fixture_transport(calls)
    call = service._call_and_validate
    save = service.executions.persist_result
    took_over = asyncio.Event()
    finish = asyncio.Event()
    replacement = []

    def expire():
        with scheduler.sessions.begin() as db:
            db.get(TaskLeaseRow, task_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)

    async def prepared(**kwargs):
        if kwargs["worker_id"] == old.id:
            expire()
            assert leases.recover_expired_leases() == 1
            replacement.append(asyncio.create_task(service.run_once(new.id, task_id=task_id)))
            await asyncio.wait_for(took_over.wait(), 20)
        else:
            took_over.set()
            await asyncio.wait_for(finish.wait(), 20)
        return await call(**kwargs)

    def transport(request):
        reply = respond(request)
        if gap == "sent" and request.method == "POST":
            expire()
        return reply

    def persisted(*args, **kwargs):
        result = save(*args, **kwargs)
        if gap == "persisted":
            expire()
        if gap == "saved":
            raise RuntimeError("lost acknowledgement")
        return result

    def interrupted(*args, **kwargs):
        raise RuntimeError("lost acknowledgement")

    handle = service._handle

    def expire_at_pause(command, *args, **kwargs):
        if (gap, command.__name__) in {
            ("requesting", "RequestPauseCommand"),
            ("confirming", "ConfirmPauseCommand"),
        }:
            expire()
        return handle(command, *args, **kwargs)

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9", transport=httpx.MockTransport(transport)
    ) as client:
        provider._client = client
        with monkeypatch.context() as fault:
            if gap == "prepared":
                fault.setattr(service, "_call_and_validate", prepared)
            if gap == "checkpointed":
                fault.setattr(service, "_pause_for_review", interrupted)
            if gap == "paused":
                fault.setattr(leases, "pause_for_review", interrupted)
            fault.setattr(service, "_handle", expire_at_pause)
            fault.setattr(service.executions, "persist_result", persisted)
            try:
                if gap in {"saved", "checkpointed", "paused"}:
                    with pytest.raises(RuntimeError, match="lost acknowledgement"):
                        await service.run_once(old.id, task_id=task_id)
                    expire()
                else:
                    with pytest.raises(AutonomousWorkerError) as lost:
                        await service.run_once(old.id, task_id=task_id)
                    assert lost.value.code == "EXECUTION_LEASE_LOST"
            finally:
                finish.set()
        before = service.executions.get_by_run(run_id)
        assert runtime.load_run(run_id).state == {
            "confirming": "pause_requested",
            "paused": "paused",
        }.get(gap, "running")
        if replacement:
            result = await replacement[0]
        else:
            assert leases.recover_expired_leases() == 1
            result = await service.run_once(new.id, task_id=task_id)
        assert await service.run_once(new.id, task_id=task_id) is None
    assert len(calls) == result.requestCount == 1
    assert result.executionId == before.executionId
    assert result.runtimeAttemptId == before.runtimeAttemptId
    assert leases.task_status(task_id) == "under_review"
    assert runtime.load_run(run_id).state == "paused"
    with scheduler.sessions() as db:
        assert db.get(TaskLeaseRow, task_id) is None
    reviewer = configure_result_reviewer(app.state.identity_service)
    pending = app.state.result_review_service.pending(reviewer)
    if gap == "sent":
        assert pending == [] and result.resultHash is None
        assert result.failureCode == "model_dispatch_outcome_unknown"
    else:
        (item,) = pending
        assert item.execution.resultHash == result.resultHash
        expected = f"checkpoint-{result.executionId[-32:]}-result-persisted"
        assert item.checkpointId == expected
        assert sum(cp.checkpoint_id == expected for cp in runtime.list_checkpoints(run_id)) == 1


@pytest.mark.asyncio
async def test_local_schedule_recovery_cannot_take_a_second_active_lease(
    schedule_app, tmp_path, monkeypatch
):
    import httpx
    from sqlalchemy import select

    from app.db.models import AgentPermissionAssignmentRow, TaskLeaseRow
    from app.models.identity import AssignPermissionRequest
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    configure_refill(schedule_app, maximum=1)
    app, actor, scheduler, provider, permissions, _ = await standing_fixture(schedule_app, tmp_path)
    leases = app.state.task_leases
    service = app.state.autonomous_worker_service
    runtime = app.state.agent_runtime_service.repository
    now = datetime.now(UTC)
    first = (await scheduler.tick(now)).task_id
    await queue_scheduled_planning(app, scheduler)
    assert runtime.load_run(RUN_PREFIX + first).state == "queued"

    def deny(task_id):
        return app.state.identity_service.assign_permission(
            actor.actor_id,
            AssignPermissionRequest(
                permission_id=permissions["runtime.checkpoint"],
                effect="deny",
                resource_type="task",
                resource_id=task_id,
            ),
        )

    def lift(decision):
        with scheduler.sessions.begin() as db:
            db.get(AgentPermissionAssignmentRow, decision.id).revoked_at = datetime.now(UTC)

    held = deny(first)
    second = (
        await scheduler.tick(now + timedelta(seconds=scheduler.policy.interval_seconds))
    ).task_id
    assert second and second != first
    await queue_scheduled_planning(app, scheduler)
    assert runtime.load_run(RUN_PREFIX + second).state == "queued"
    interrupted = leases.register_worker("interrupted", "interrupted", 60)
    active = leases.register_worker("active", "active", 60)
    recovery = leases.register_worker("recovery", "recovery", 60)
    calls = []

    async def crash(**kwargs):
        raise RuntimeError("before dispatch")

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        transport=httpx.MockTransport(planner_fixture_transport(calls)),
    ) as client:
        provider._client = client
        with monkeypatch.context() as m:
            m.setattr(service, "_call_and_validate", crash)
            with pytest.raises(RuntimeError, match="before dispatch"):
                await service.run_once(interrupted.id, task_id=second)
        assert service.executions.get_by_run(RUN_PREFIX + second).stage == "prepared"
        with scheduler.sessions.begin() as db:
            db.get(TaskLeaseRow, second).expires_at = now - timedelta(seconds=1)
        assert leases.recover_expired_leases() == 1
        paused = deny(second)
        with scheduler.sessions() as db:
            assert scheduler.admission_capacity(db).work_slots_used == 0
        lift(held)
        original = service._call_and_validate

        async def overlapping_workers(**kwargs):
            if kwargs["execution"].taskId == first:
                with scheduler.sessions() as db:
                    assert scheduler.admission_capacity(db).work_slots_used == 1
                lift(paused)
                other = await service.run_once(recovery.id, task_id=second)
                assert not calls and other is None
                with scheduler.sessions() as db:
                    assert list(db.scalars(select(TaskLeaseRow.task_id))) == [first]
            return await original(**kwargs)

        with monkeypatch.context() as m:
            m.setattr(service, "_call_and_validate", overlapping_workers)
            result = await service.run_once(active.id, task_id=first)
        assert result.resultHash and len(calls) == 1
        recovered = await service.run_once(recovery.id, task_id=second)
        assert recovered.resultHash and len(calls) == 2
    with scheduler.sessions() as db:
        assert not list(db.scalars(select(TaskLeaseRow.task_id)))


@pytest.mark.asyncio
@pytest.mark.parametrize("crash_stage", ["prepared", "call_started", "response_received"])
async def test_local_schedule_recovery_respects_dispatch_reservation(
    schedule_app, tmp_path, monkeypatch, crash_stage
):
    import httpx
    from sqlalchemy import func, select

    from app.db.models import AuditEventRow, OutboxEventRow, TaskLeaseRow
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, _, scheduler, provider, _, _ = await standing_fixture(schedule_app, tmp_path)
    task_id = (await scheduler.tick(datetime.now(UTC))).task_id
    await queue_scheduled_planning(app, scheduler)
    run_id = RUN_PREFIX + task_id
    leases = app.state.task_leases
    worker = leases.register_worker("original", "original", 60)
    service = app.state.autonomous_worker_service
    repository = service.executions
    response_received = repository.record_response_received
    calls = []

    async def crash_before_call(**kwargs):
        raise RuntimeError("interrupted")

    def crash_after_call(*args, **kwargs):
        if crash_stage == "response_received":
            response_received(*args, **kwargs)
        raise RuntimeError("interrupted")

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:9",
        transport=httpx.MockTransport(planner_fixture_transport(calls)),
    ) as client:
        provider._client = client
        with monkeypatch.context() as crash:
            if crash_stage == "prepared":
                crash.setattr(service, "_call_and_validate", crash_before_call)
            else:
                crash.setattr(repository, "record_response_received", crash_after_call)
            with pytest.raises(RuntimeError, match="interrupted"):
                await service.run_once(worker.id, task_id=task_id)
        interrupted = repository.get_by_run(run_id)
        assert interrupted.stage == crash_stage
        assert len(calls) == interrupted.requestCount == int(crash_stage != "prepared")
        with scheduler.sessions.begin() as db:
            db.get(TaskLeaseRow, task_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
        assert leases.recover_expired_leases() == 1
        replacement = leases.register_worker("replacement", "replacement", 60)
        result = await service.run_once(replacement.id, task_id=task_id)
        assert await service.run_once(replacement.id, task_id=task_id) is None
    assert result.executionId == interrupted.executionId
    assert result.stage == "human_review_required"
    assert len(calls) == result.requestCount == 1
    if crash_stage == "prepared":
        assert result.resultHash is not None
    else:
        assert result.resultHash is None
        assert result.failureCode == "model_dispatch_outcome_unknown"
    assert leases.task_status(task_id) == "under_review"
    assert app.state.agent_runtime_service.repository.load_run(run_id).state == "paused"
    with scheduler.sessions() as db:
        assert db.get(TaskLeaseRow, task_id) is None
        for cls in (AuditEventRow, OutboxEventRow):
            assert (
                db.scalar(
                    select(func.count())
                    .select_from(cls)
                    .where(cls.event_type == "model.call.started")
                )
                == 1
            )


@pytest.mark.asyncio
async def test_local_schedule_rechecks_at_lease_write(schedule_app, tmp_path, monkeypatch):
    from app.self_improvement.scheduled_planning import queue_scheduled_planning

    app, actor, scheduler, _, _, grant = await standing_fixture(schedule_app, tmp_path)
    task_id = (await scheduler.tick(datetime.now(UTC))).task_id
    await queue_scheduled_planning(app, scheduler)
    leases = app.state.task_leases
    original = leases.acquire_task
    called = []

    def revoke(*args, **kwargs):
        called.append(1)
        app.state.identity_service.assign_permission(
            actor.actor_id, grant.model_copy(update={"effect": "deny"})
        )
        return original(*args, **kwargs)

    monkeypatch.setattr(leases, "acquire_task", revoke)
    worker = leases.register_worker("revoke", "revoke", 60)
    assert await app.state.autonomous_worker_service.run_once(worker.id, task_id=task_id) is None
    assert called == [1]
    assert app.state.repository.get_task_durable(task_id).status == "queued"


@pytest.mark.asyncio
@pytest.mark.parametrize("first_access", ["legacy", "denied", "expired", "review", "interrupted"])
async def test_local_schedule_admits_an_independent_scope_without_rebinding_prior_work(
    schedule_app, tmp_path, first_access
):
    from app.db.models import AgentPermissionAssignmentRow
    from app.models.identity import AssignPermissionRequest
    from app.self_improvement.schedule import ImprovementScheduler
    from app.self_improvement.scheduled_planning import RUN_PREFIX, queue_scheduled_planning

    app, actor, scheduler, *_ = configure_refill(schedule_app, maximum=1)
    now = datetime.now(UTC)
    if first_access == "legacy":
        first = await scheduler.tick(now)
    app, actor, scheduler, provider, permissions, grant = await standing_fixture(
        schedule_app, tmp_path
    )
    if first_access == "legacy":
        with scheduler.sessions() as db:
            assert scheduler.admission_capacity(db).work_slots_used == 1
        scheduler.policy = scheduler.policy.model_copy(
            update={"hold_unstarted_task_id": first.task_id}
        )
    else:
        first = await scheduler.tick(now)
        if first_access == "denied":
            app.state.identity_service.assign_permission(
                actor.actor_id,
                AssignPermissionRequest(
                    permission_id=permissions["runtime.queue"],
                    effect="deny",
                    resource_type="task",
                    resource_id=first.task_id,
                ),
            )
        else:
            if first_access == "interrupted":
                from app.db.models import TaskLeaseRow

                await queue_scheduled_planning(app, scheduler)
                leases = app.state.task_leases
                worker = leases.register_worker("paused", "paused", 60)

                async def crash(**kwargs):
                    raise RuntimeError("before request")

                with pytest.MonkeyPatch.context() as fault:
                    service = app.state.autonomous_worker_service
                    fault.setattr(service, "_call_and_validate", crash)
                    with pytest.raises(RuntimeError, match="before request"):
                        await service.run_once(worker.id, task_id=first.task_id)
                with scheduler.sessions.begin() as db:
                    db.get(TaskLeaseRow, first.task_id).expires_at = now - timedelta(seconds=1)
                assert leases.recover_expired_leases() == 1
            if first_access == "review":
                import httpx

                await queue_scheduled_planning(app, scheduler)
                worker = app.state.task_leases.register_worker("review", "review", 60)
                async with httpx.AsyncClient(
                    base_url="http://127.0.0.1:9",
                    transport=httpx.MockTransport(planner_fixture_transport([])),
                ) as client:
                    provider._client = client
                    result = await app.state.autonomous_worker_service.run_once(
                        worker.id, task_id=first.task_id
                    )
                    assert result.stage == "human_review_required"
            with scheduler.sessions.begin() as db:
                row = db.get(
                    AgentPermissionAssignmentRow, scheduler.policy.local_runtime_assignment_id
                )
                row.starts_at = now - timedelta(days=2)
                row.expires_at = now - timedelta(days=1)
            replacement = app.state.identity_service.assign_permission(actor.actor_id, grant)
            scheduler.policy = scheduler.policy.model_copy(
                update={"local_runtime_assignment_id": replacement.id}
            )
    app.state.settings.improvement_schedule_json = scheduler.policy.model_dump_json()
    restarted = ImprovementScheduler(
        app.state.repository,
        app.state.broker,
        app.state.identity_service,
        app.state.settings.improvement_schedule_policy,
        source_factory=scheduler.source_factory,
        resources=lambda: True,
    )
    with restarted.sessions() as db:
        assert restarted.admission_capacity(db).work_slots_used == 0
    second = await restarted.tick(now + timedelta(seconds=scheduler.policy.interval_seconds))
    assert second.outcome == "selected" and second.task_id != first.task_id
    await queue_scheduled_planning(app, restarted)
    runtime = app.state.agent_runtime_service.repository
    earlier = runtime.load_run(RUN_PREFIX + first.task_id)
    status = app.state.repository.get_task_durable(first.task_id).status
    if first_access == "review":
        assert earlier.state == "paused" and status == "under_review"
    elif first_access == "interrupted":
        assert earlier.state == "running" and status == "retrying"
        assert await service.run_once(worker.id, task_id=first.task_id) is None
        assert service.executions.get_by_run(RUN_PREFIX + first.task_id).requestCount == 0
    else:
        assert earlier is None and status == "queued"
    assert runtime.load_run(RUN_PREFIX + second.task_id).state == "queued"
    with restarted.sessions() as db:
        assert restarted.admission_capacity(db).work_slots_used == 1
        count, scopes = restarted.backlog.backlog.active_scopes_in_session(db)
        assert count == len(scopes) == 2

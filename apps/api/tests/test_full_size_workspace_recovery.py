"""Opt-in Windows rehearsal of native workspace recovery under SQLite writes."""

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from time import monotonic

import pytest
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, TaskAttemptRow
from app.main import create_app
from app.models.agent_runtime import (
    BeginAttemptCommand,
    ClaimAgentRunCommand,
    ConfirmCancellationCommand,
    ConfirmCancellationStartCommand,
    CreateAgentRunCommand,
    QueueAgentRunCommand,
    RequestCancellationCommand,
    StartAttemptCommand,
)
from app.models.self_build import ApproveWorkspaceRequest, ReserveWorkspaceRequest, WorkspaceIntent
from app.self_build.creation_service import WorkspaceCreationService

pytest_plugins = ["tests.test_workspace_creation_service"]
pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or os.getenv("JARVIS_RUN_FULL_SIZE_REHEARSAL") != "1",
    reason="set JARVIS_RUN_FULL_SIZE_REHEARSAL=1 for the isolated Windows rehearsal",
)

FILE_COUNT = 1166
APPROVAL_SECONDS = 3600
LEASE_SECONDS = 120


@pytest.fixture
def native_approval_window():
    return {"valid_for_seconds": APPROVAL_SECONDS}


@pytest.fixture
def worker_sidecar(creation):
    app = create_app(
        database_url=creation[0].state.settings.database_url,
        recover_interrupted_workflow=False,
    )
    try:
        yield app
    finally:
        app.state.engine.dispose()


class InterruptedMaterialization(RuntimeError):
    """The caller exits after the native checkpoint has been committed."""


def interrupt_at_file(service, monkeypatch, count, actor, workspace_id, request):
    transition = service.transition

    def interrupted(*args, **kwargs):
        record = transition(*args, **kwargs)
        if record.state == "materializing" and record.completed_file_count == count:
            raise InterruptedMaterialization
        return record

    with monkeypatch.context() as patch, pytest.raises(InterruptedMaterialization):
        patch.setattr(service, "transition", interrupted)
        service.create(actor, workspace_id, request)
    prefix = WorkspaceCreationService(service.app).read(actor, workspace_id)
    assert prefix.completed_file_count == count
    assert prefix.checkpoint_id
    return prefix


def workspace_evidence(service, actor, workspace_id, run_id):
    checkpoints = service.runtime.checkpoints_authorized(run_id, actor)
    with service.repository.sessions() as session:
        events = session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.event_type == "self_build.workspace_creation.phase_recorded")
            .order_by(AuditEventRow.sequence_number)
        )
        records = [
            event.payload["payload"]["record"]
            for event in events
            if event.payload["payload"]["record"]["workspace_id"] == workspace_id
        ]
    return checkpoints, records


def materialized_file_identities(root):
    identities = {}
    for path in root.rglob("*.py"):
        stat = path.stat()
        identities[path.relative_to(root)] = (stat.st_dev, stat.st_ino, stat.st_mtime_ns)
    return identities


def reserve_replacement(service, actor, operator, workspace_id, new_lease):
    prior = service.workspace.read(actor, workspace_id)
    runtime = service.runtime
    snapshot = runtime.read_run_authorized(prior.plan.runtime_run_id, actor)
    replacement_run_id = "run-worker-stop-recovery"
    original_attempt = snapshot.active_attempt_id
    for command, details in (
        (
            RequestCancellationCommand,
            {
                "reason_code": "operator_cancel",
                "requester_reference": actor.actor_id,
                "detail": "Recover after native worker stop",
            },
        ),
        (ConfirmCancellationStartCommand, {}),
        (ConfirmCancellationCommand, {}),
    ):
        snapshot = runtime.handle_authorized(
            command(
                run_id=prior.plan.runtime_run_id,
                command_id=f"rehearsal-cancel-{snapshot.version}",
                expected_run_version=snapshot.version,
                timestamp=datetime.now(UTC),
                **details,
            ),
            actor,
        ).snapshot
    assert snapshot.state == "cancelled"

    started = datetime.now(UTC)
    replacement = runtime.handle_authorized(
        CreateAgentRunCommand(
            specification=snapshot.specification.model_copy(
                update={
                    "run_id": replacement_run_id,
                    "idempotency_key": "rehearsal-worker-stop-recovery",
                    "created_at": started,
                    "deadline": started + timedelta(hours=1),
                }
            ),
            command_id="rehearsal-new-run",
            expected_run_version=0,
            timestamp=started,
        ),
        actor,
    ).snapshot
    for command, details in (
        (QueueAgentRunCommand, {}),
        (ClaimAgentRunCommand, {"executor_reference": new_lease.workerId}),
        (BeginAttemptCommand, {"executor_reference": new_lease.workerId}),
    ):
        replacement = runtime.handle_authorized(
            command(
                run_id=replacement_run_id,
                command_id=f"rehearsal-replacement-{replacement.version}",
                expected_run_version=replacement.version,
                timestamp=datetime.now(UTC),
                **details,
            ),
            actor,
        ).snapshot
    replacement = runtime.handle_authorized(
        StartAttemptCommand(
            run_id=replacement_run_id,
            command_id="rehearsal-start-replacement",
            expected_run_version=replacement.version,
            timestamp=datetime.now(UTC),
            attempt_id=replacement.active_attempt_id,
        ),
        actor,
    ).snapshot
    assert replacement.state == "running"
    assert replacement.active_attempt_id != original_attempt

    intent = WorkspaceIntent(
        repository_id=prior.plan.repository_id,
        runtime_run_id=replacement_run_id,
        base_sha=prior.plan.base_sha,
    )
    plan = service.workspace.preview(actor, intent)
    request = ReserveWorkspaceRequest(
        **intent.model_dump(),
        expected_plan_hash=plan.plan_hash,
        approval_id=prior.approval_id,
        worker_id=new_lease.workerId,
        lease_token=new_lease.leaseToken,
    )
    with pytest.raises(DomainError) as refused:
        service.workspace.reserve(actor, request)
    assert refused.value.code == "SELF_BUILD_APPROVAL_REQUIRED"
    approval = service.workspace.approve(
        operator,
        ApproveWorkspaceRequest(**intent.model_dump(), expected_plan_hash=plan.plan_hash),
    )
    return service.workspace.reserve(
        actor, request.model_copy(update={"approval_id": approval.approval_id})
    )


@pytest.mark.parametrize("git_workspace", [FILE_COUNT], indirect=True)
def test_full_size_workspace_resume_with_heartbeats_and_lease_renewals(
    creation, worker_sidecar, monkeypatch
):
    app, actor, _, service, workspace_id, request, _ = creation
    started = monotonic()
    finished = Event()
    pulse_started = Event()
    leases = worker_sidecar.state.task_leases
    settings = worker_sidecar.state.settings
    heartbeat_interval = settings.autonomous_worker_poll_interval_ms / 1000
    renewal_interval = 4 if os.getenv("JARVIS_FULL_SIZE_STRESS_RENEWALS") == "1" else 60
    expected = service.preview(actor, workspace_id, request.inspection_id)
    assert expected.file_count == FILE_COUNT
    task_id = expected.workspace.task_id
    run_id = expected.workspace.runtime_run_id
    root = Path(service.workspace.policies.get("jarvis").worktree_root) / workspace_id

    def pulse():
        heartbeats = renewals = 0
        longest_heartbeat = 0
        renew_after = monotonic()
        while not finished.is_set():
            heartbeat_started = monotonic()
            leases.heartbeat_worker(request.worker_id)
            longest_heartbeat = max(longest_heartbeat, monotonic() - heartbeat_started)
            heartbeats += 1
            if monotonic() >= renew_after:
                lease = leases.renew_lease(
                    task_id, request.worker_id, request.lease_token, LEASE_SECONDS
                )
                assert lease.leaseToken == request.lease_token
                renewals += 1
                renew_after = monotonic() + renewal_interval
            pulse_started.set()
            finished.wait(heartbeat_interval)
        return heartbeats, renewals, longest_heartbeat

    with ThreadPoolExecutor(max_workers=1) as pool:
        pulses = pool.submit(pulse)
        try:
            assert pulse_started.wait(10)
            prefix = interrupt_at_file(service, monkeypatch, 243, actor, workspace_id, request)
            file_identities = materialized_file_identities(root)
            print(f"Resuming the acknowledged {prefix.completed_file_count}-file checkpoint")
            recovered = WorkspaceCreationService(app).create(actor, workspace_id, request)
            elapsed = monotonic() - started
        finally:
            finished.set()
            heartbeats, renewals, longest_heartbeat = pulses.result(timeout=10)

    assert heartbeats > 4 and renewals > 1
    assert longest_heartbeat < settings.autonomous_worker_heartbeat_interval_seconds
    assert elapsed < APPROVAL_SECONDS
    assert recovered.state == "ready" and recovered.completed_file_count == FILE_COUNT
    assert recovered.operation_id == prefix.operation_id
    assert recovered.attempt_id == prefix.attempt_id
    assert recovered.registration_digest == prefix.registration_digest
    checkpoints, records = workspace_evidence(service, actor, workspace_id, run_id)
    cursors = [checkpoint.resume_cursor for checkpoint in checkpoints]
    assert cursors == [
        "prepared",
        "git_created",
        *(f"materializing-{index}" for index in range(1, FILE_COUNT + 1)),
        "ready",
    ]
    assert checkpoints[prefix.completed_file_count + 1].checkpoint_id == prefix.checkpoint_id
    assert [
        row["completed_file_count"] for row in records if row["state"] == "materializing"
    ] == list(range(1, FILE_COUNT + 1))
    assert sum(row["state"] == "git_created" for row in records) == 1
    assert sum(row["state"] == "finalizing" for row in records) == 1
    assert len(file_identities) == prefix.completed_file_count
    final_identities = materialized_file_identities(root)
    assert len(final_identities) == FILE_COUNT
    assert {path: final_identities[path] for path in file_identities} == file_identities
    assert (root / "source.py").read_bytes() == b"value = 1\n"
    assert (root / "module-29" / "item-1165.py").read_bytes().startswith(b"value = 1165\n")
    assert 14_000_000 < sum(path.stat().st_size for path in root.rglob("*.py")) < 17_000_000
    print(
        f"Native checkout ready in {elapsed:.1f}s with {heartbeats} heartbeats and {renewals} renewals "
        f"at a {renewal_interval}s renewal interval; longest heartbeat {longest_heartbeat:.3f}s"
    )


@pytest.mark.parametrize("git_workspace", [32], indirect=True)
def test_worker_stop_requires_new_approved_workspace(creation, monkeypatch):
    app, actor, operator, service, workspace_id, request, _ = creation
    prefix = interrupt_at_file(service, monkeypatch, 12, actor, workspace_id, request)
    task_id, run_id = prefix.plan.workspace.task_id, prefix.plan.workspace.runtime_run_id
    before = workspace_evidence(service, actor, workspace_id, run_id)
    root = Path(service.workspace.policies.get("jarvis").worktree_root) / workspace_id
    file_identities = materialized_file_identities(root)

    leases = app.state.task_leases
    stopped = leases.stop_worker(request.worker_id)
    assert stopped.status == "stopped"
    successor = leases.register_worker("successor", "isolated-rehearsal-successor")
    acquired = leases.acquire_task(successor.id, task_id=task_id)
    assert acquired is not None
    _, new_lease = acquired
    assert new_lease.leaseToken != request.lease_token
    with service.repository.sessions() as session:
        original_attempt = session.scalar(
            select(TaskAttemptRow).where(TaskAttemptRow.lease_token == request.lease_token)
        )
        assert original_attempt is not None
        assert original_attempt.ended_at is not None
        assert original_attempt.outcome == "worker_stopped"
        assert new_lease.attemptNumber == original_attempt.attempt_number + 1
    successor_request = request.model_copy(
        update={"worker_id": successor.id, "lease_token": new_lease.leaseToken}
    )
    resumed = WorkspaceCreationService(app)
    for candidate in (request, successor_request):
        with pytest.raises(DomainError) as refused:
            resumed.create(actor, workspace_id, candidate)
        assert refused.value.code == "SELF_BUILD_RECOVERY_REQUIRED"

    assert resumed.read(actor, workspace_id) == prefix
    assert workspace_evidence(resumed, actor, workspace_id, run_id) == before
    assert len(file_identities) == prefix.completed_file_count
    assert materialized_file_identities(root) == file_identities
    assert resumed.workspace.read(actor, workspace_id).recovery_required
    successor_workspace = reserve_replacement(resumed, actor, operator, workspace_id, new_lease)
    assert successor_workspace.workspace_id != workspace_id
    assert successor_workspace.worker_id == successor.id
    assert successor_workspace.state == "reserved" and not successor_workspace.recovery_required
    assert not root.with_name(successor_workspace.workspace_id).exists()
    assert resumed.read(actor, workspace_id) == prefix
    assert workspace_evidence(resumed, actor, workspace_id, run_id) == before
    assert materialized_file_identities(root) == file_identities
    print(
        f"Worker stop retained the {prefix.completed_file_count}-file checkpoint "
        "and required independent approval for the replacement reservation"
    )

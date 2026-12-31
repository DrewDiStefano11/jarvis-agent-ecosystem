"""Native creation intent, exact authority, checkpoint crash gaps and migration."""

import json
from datetime import datetime, timedelta
from pathlib import Path
from subprocess import TimeoutExpired

import pytest
from alembic import command
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, DevelopmentWorkspaceRow, OutboxEventRow, SystemStateRow
from app.models.agent_runtime import BeginAttemptCommand, StartAttemptCommand
from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
from app.models.workspace_creation import ApproveWorkspaceCreation, CreateWorkspaceRequest
from app.repositories.process_slots import CapacityUnavailable
from app.self_build import checkout_driver
from app.self_build.creation_admission import WorkspaceCreationSlots
from app.self_build.creation_service import WorkspaceCreationService
from app.self_build.policy import digest
from app.source_mutation import history
from app.source_mutation.repository import SourceMutationRow
from app.source_mutation.service import intent_digest
from tests.agent_runtime_testkit import ts
from tests.test_autonomous_worker_migration import migration_config

pytest_plugins = ["tests.test_self_build_git_inspection"]


@pytest.fixture
def editing(creation, native_test_source_path, request):
    from contextlib import ExitStack
    from types import SimpleNamespace

    from app.models.development_validation import CodeState
    from app.models.source_change import (
        PlanReferences,
        SourceChange,
        SourceChangeIntent,
        SourceIdentity,
    )
    from app.models.source_edit_planning import PersistEditingPlanRequest
    from app.models.source_mutation import ApplySourceMutation, ApproveSourceMutation
    from app.source_change.planner import observation_identity
    from app.source_edit_planning.service import SourceEditingPlanService
    from app.source_mutation.driver import content, observe
    from app.source_mutation.service import SourceMutationService
    from app.tool_execution.filesystem import open_directory

    app, actor, operator, creator, workspace_id, creation_request, _ = creation
    ready = creator.create(actor, workspace_id, creation_request)
    permission = app.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_build.workspace.source_edit",
            display_name="Edit approved owned source",
            resource_type="task",
            action="source_edit",
        ),
    )
    scope = dict(permission_id=permission.id, resource_type="task", resource_id="task-demo")
    for principal in (actor, operator):
        app.state.identity_service.assign_permission(
            principal.actor_id, AssignPermissionRequest(effect="allow", **scope)
        )
    policy = creator.workspace.policies.get("jarvis")
    target = Path(policy.worktree_root) / workspace_id
    operation = getattr(request, "param", "modify")
    source_path = "new.py" if operation == "add" else native_test_source_path
    before, after = content(b"value = 1\n", "100644"), content(b"value = 2\n", "100644")
    change = SourceChange(
        path=source_path,
        operation=operation,
        before=before.model_dump(exclude={"text"}) if operation != "add" else None,
        after=after if operation != "delete" else None,
    )
    source = SourceIdentity(
        repository_identity=policy.repository_identity,
        head_sha=ready.plan.workspace.base_sha,
        base_sha=ready.plan.workspace.base_sha,
        observation_digest="0" * 64,
    )
    with ExitStack() as stack:
        root = open_directory(stack, target, internal=True)
        observation, _ = observe(
            stack, root, SimpleNamespace(source=source, changes=(change,)), {change.path: "100644"}
        )
    with creator.repository.sessions() as session:
        row = creator.repository.lookup(session, workspace_id)
        reservation = creator.repository.contract(row)
        reference = row.approval_id
    proposal = SourceEditingPlanService(app).persist(
        actor,
        PersistEditingPlanRequest(
            workspace_id=workspace_id,
            expected_workspace_version=reservation.version,
            expected_workspace_plan_hash=reservation.plan.plan_hash,
            command_id="editing-fixture",
            source_intent=SourceChangeIntent(
                source=observation_identity(observation),
                references=PlanReferences(
                    original_plan_hash=reservation.plan.plan_hash, authorization_reference=reference
                ),
                changes=(change,),
            ),
        ),
        observation,
        CodeState(
            repository_identity=source.repository_identity,
            head_sha=source.head_sha,
            base_sha=source.base_sha,
            changes=(),
        ),
    )
    service = SourceMutationService(app)
    plan = service.preview(actor, proposal.record_id)
    approval = service.approve(
        operator,
        ApproveSourceMutation(
            editing_record_id=proposal.record_id, expected_plan_hash=plan.plan_hash
        ),
    )
    request = ApplySourceMutation(
        editing_record_id=proposal.record_id,
        expected_plan_hash=plan.plan_hash,
        approval_id=approval.approval_id,
        worker_id=creation_request.worker_id,
        lease_token=creation_request.lease_token,
    )
    from app.tool_execution.filesystem import windows_native_path

    return app, actor, operator, service, request, Path(windows_native_path(target)), scope


def test_history_phase_order_survives_event_session_resets(editing, monkeypatch):
    from app.source_mutation.artifacts import ArtifactManifestReader

    app, actor, _, service, request, _, _ = editing
    handle = service.runtime.handle_authorized

    def interrupted(command, *args, **kwargs):
        result = handle(command, *args, **kwargs)
        if command.state_reference.startswith(
            "source-mutation:"
        ) and command.resume_cursor.endswith("staged"):
            raise RuntimeError("after staged checkpoint")
        return result

    monkeypatch.setattr(service.runtime, "handle_authorized", interrupted)
    with pytest.raises(RuntimeError, match="after staged checkpoint"):
        service.apply(actor, request)
    monkeypatch.setattr(service.runtime, "handle_authorized", handle)

    def reset_session():
        # Exercise the repository's actual reset cursor and its durable update,
        # preserving the non-demo workflow data/lease while changing sessions.
        app.state.repository.reset_sequence()
        with service.repository.leases._write() as session:
            state = session.get(SystemStateRow, 1)
            state.event_session_id = app.state.repository.event_session_id
            state.current_sequence_number = 0

    reset_session()
    completed = service.apply(actor, request)
    current_session = app.state.repository.event_session_id
    with service.repository.sessions() as session:
        phases = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "self_build.source_mutation.phase_recorded"
                )
            )
        )
        older = [
            event.sequence_number for event in phases if event.event_session_id != current_session
        ]
        newer = [
            event.sequence_number for event in phases if event.event_session_id == current_session
        ]
        assert max(older) > max(newer)
    evidence = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert evidence.record == completed and evidence.journal_checkpoint_acknowledged
    assert ArtifactManifestReader(app).read(actor, request.editing_record_id).artifacts
    # No mutation phase exists in this further session; history still uses the
    # latest completed session rather than requiring the current session.
    reset_session()
    assert (
        history.MutationHistoryReader(app).read(actor, request.editing_record_id).record
        == completed
    )


def test_source_mutation_service_has_exact_checkpoint_and_transactional_outbox(editing):
    from app.source_mutation.repository import SourceMutationRow
    from app.source_mutation.service import SourceMutationService, intent_digest

    app, actor, _, service, request, target, _ = editing
    result = service.apply(actor, request)
    assert result.state == "complete" and result.completed_count == 1 and result.checkpoint_id
    assert (target / "source.py").read_bytes() == b"value = 2\n"
    assert SourceMutationService(app).apply(actor, request) == result
    with service.repository.sessions() as session:
        stored = session.get(SourceMutationRow, request.editing_record_id)
        assert stored.integrity_digest == intent_digest(result)
        audit = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type.like("self_build.source_mutation.%")
                )
            )
        )
        outbox = list(
            session.scalars(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type.like("self_build.source_mutation.%")
                )
            )
        )
        assert {event.sequence_number for event in audit} == {
            event.sequence_number for event in outbox
        }
        assert len(audit) >= 8
        assert "value =" not in json.dumps([event.payload for event in audit])
        assert request.lease_token not in json.dumps([event.payload for event in audit])
        assert all(
            event.payload["payload"]["authorizationApprovalId"] == request.approval_id
            for event in audit
            if event.event_type != "self_build.source_mutation.approved"
        )
    checkpoints = service.runtime.checkpoints_authorized(result.plan.runtime_run_id, actor)
    measured = [
        item
        for item in checkpoints
        if item.state_reference == "source-mutation:" + result.operation_id
    ]
    assert len(measured) == 5 and measured[-1].checkpoint_id == result.checkpoint_id


@pytest.mark.parametrize("entrypoint", ["apply", "prepare"])
def test_unsupported_source_mutation_platform_refuses_before_durable_intent(
    editing, monkeypatch, entrypoint
):
    from app.source_mutation import driver as mutation_driver
    from app.source_mutation.repository import SourceMutationRow

    app, actor, _, service, request, target, _ = editing
    before = service.runtime.checkpoints_authorized("run-1", actor)
    supported = mutation_driver.supports_mutation
    monkeypatch.setattr(mutation_driver, "supports_mutation", lambda: False)
    with pytest.raises(DomainError) as failure:
        getattr(service, entrypoint)(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_PLATFORM_UNAVAILABLE"
    with service.repository.sessions() as session:
        assert session.get(SourceMutationRow, request.editing_record_id) is None
        assert not session.scalar(
            select(AuditEventRow.id).where(
                AuditEventRow.event_type.like("self_build.source_mutation.prepared%")
            )
        )
    assert service.runtime.checkpoints_authorized("run-1", actor) == before
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    monkeypatch.setattr(mutation_driver, "supports_mutation", supported)
    assert service.apply(actor, request).state == "complete"
    assert (target / "source.py").read_bytes() == b"value = 2\n"


def test_source_mutation_index_remains_pinned_through_intent_persistence(editing, monkeypatch):
    import subprocess

    from app.source_mutation.repository import SourceMutationRow

    _, actor, _, service, request, target, _ = editing
    configured = Path(service.workspace.policies.get("jarvis").worktree_root) / target.name
    executable = str(service.creation.git.tool().executable)
    persist = service._prepare
    attempted = []

    def guarded(*args, **kwargs):
        outcome = subprocess.run(
            [
                executable,
                "-C",
                str(configured),
                "update-index",
                "--assume-unchanged",
                "--",
                "source.py",
            ],
            capture_output=True,
        )
        assert outcome.returncode != 0
        attempted.append(True)
        return persist(*args, **kwargs)

    monkeypatch.setattr(service, "_prepare", guarded)
    with pytest.raises(DomainError) as failure:
        service.prepare(actor, request)
    assert failure.value.code == "SELF_BUILD_GIT_STATE_CHANGED"
    assert attempted == [True]
    with service.repository.sessions() as session:
        assert session.get(SourceMutationRow, request.editing_record_id) is None
        assert not session.scalar(
            select(AuditEventRow.id).where(
                AuditEventRow.event_type == "self_build.source_mutation.prepared"
            )
        )
    flags = subprocess.run(
        [executable, "-C", str(configured), "ls-files", "-v", "-z"], check=True, capture_output=True
    ).stdout
    assert flags == b"H source.py\0"
    monkeypatch.setattr(service, "_prepare", persist)
    assert service.apply(actor, request).state == "complete"


@pytest.mark.parametrize("flag", ["assume-unchanged", "skip-worktree"])
@pytest.mark.parametrize("entrypoint", ["prepare", "apply"])
def test_source_mutation_index_flags_refuse_before_intent_and_can_retry(editing, flag, entrypoint):
    import subprocess

    from app.source_mutation.repository import SourceMutationRow

    _, actor, _, service, request, target, _ = editing
    policy = service.workspace.policies.get("jarvis")
    configured = Path(policy.worktree_root) / target.name
    executable = str(service.creation.git.tool().executable)

    def set_flag(value):
        subprocess.run(
            [executable, "-C", str(configured), "update-index", "--" + value, "--", "source.py"],
            check=True,
            capture_output=True,
        )

    set_flag(flag)
    before = {
        path.name: (path.read_bytes(), path.stat().st_ino)
        for path in target.iterdir()
        if path.is_file()
    }
    checkpoints = service.runtime.checkpoints_authorized("run-1", actor)
    with pytest.raises(DomainError) as failure:
        getattr(service, entrypoint)(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_INDEX_CONFLICT"
    with service.repository.sessions() as session:
        assert session.get(SourceMutationRow, request.editing_record_id) is None
        assert not session.scalar(
            select(AuditEventRow.id).where(
                AuditEventRow.event_type == "self_build.source_mutation.prepared"
            )
        )
    assert service.runtime.checkpoints_authorized("run-1", actor) == checkpoints
    assert before == {
        path.name: (path.read_bytes(), path.stat().st_ino)
        for path in target.iterdir()
        if path.is_file()
    }
    set_flag("no-" + flag)
    assert service.apply(actor, request).state == "complete"
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize(
    "boundary",
    ["hash", "approval", "lease", "permission", "stop", "self_approval", "foreign_actor"],
)
def test_source_mutation_authority_loss_refuses_before_intent_or_files(editing, boundary):
    from app.models.source_mutation import ApproveSourceMutation
    from app.source_mutation.repository import SourceMutationRow

    app, actor, operator, service, request, target, scope = editing
    if boundary == "hash":
        request = request.model_copy(update={"expected_plan_hash": "0" * 64})
    elif boundary == "approval":
        request = request.model_copy(update={"approval_id": "foreign"})
    elif boundary == "lease":
        request = request.model_copy(update={"lease_token": "foreign"})
    elif boundary == "permission":
        app.state.identity_service.assign_permission(
            actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
        )
    elif boundary == "stop":
        with service.repository.leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    elif boundary == "self_approval":
        with pytest.raises(DomainError):
            service.approve(
                actor,
                ApproveSourceMutation(
                    editing_record_id=request.editing_record_id,
                    expected_plan_hash=request.expected_plan_hash,
                ),
            )
        return
    elif boundary == "foreign_actor":
        actor = operator
    with pytest.raises(DomainError):
        service.apply(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    with service.repository.sessions() as session:
        assert session.get(SourceMutationRow, request.editing_record_id) is None


@pytest.mark.parametrize(
    "gap",
    [
        "before_checkpoint",
        "after_checkpoint",
        "after_stage_claim",
        "after_original_move",
        "after_publication",
        "finalizing",
    ],
)
def test_source_mutation_durable_crash_gaps_recover_same_operation(editing, monkeypatch, gap):
    from app.source_mutation import driver as mutation_driver
    from app.source_mutation.service import SourceMutationService

    app, actor, _, service, request, target, _ = editing
    native_checkpoint, native_rename = (
        service.runtime.handle_authorized,
        mutation_driver.rename_pinned,
    )
    crashed = []

    def checkpoint_crash(command, *args, **kwargs):
        editing_phase = command.state_reference.startswith("source-mutation:")
        chosen = (
            editing_phase
            and not crashed
            and (
                gap in {"before_checkpoint", "after_checkpoint"}
                or (gap == "after_stage_claim" and command.resume_cursor.endswith("staged"))
                or (gap == "finalizing" and command.resume_cursor.startswith("complete"))
            )
        )
        if chosen and gap == "before_checkpoint":
            crashed.append(True)
            raise RuntimeError("injected crash")
        result = native_checkpoint(command, *args, **kwargs)
        if chosen:
            crashed.append(True)
            raise RuntimeError("injected crash")
        return result

    def rename_crash(fd, leaf):
        native_rename(fd, leaf)
        if not crashed and (
            (gap == "after_original_move" and leaf.endswith(".before"))
            or (gap == "after_publication" and leaf == "source.py")
        ):
            crashed.append(True)
            raise RuntimeError("injected crash")

    monkeypatch.setattr(service.runtime, "handle_authorized", checkpoint_crash)
    monkeypatch.setattr(mutation_driver, "rename_pinned", rename_crash)
    with pytest.raises(RuntimeError, match="injected crash"):
        service.apply(actor, request)
    pending = service.current(actor, request)[0]
    monkeypatch.setattr(service.runtime, "handle_authorized", native_checkpoint)
    monkeypatch.setattr(mutation_driver, "rename_pinned", native_rename)
    result = SourceMutationService(app).apply(actor, request)
    assert result.state == "complete" and result.operation_id == pending.operation_id
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("editing", ["modify", "delete"], indirect=True)
def test_recovery_refuses_foreign_original_after_pre_rename_crash(editing, monkeypatch):
    from app.source_mutation import driver as mutation_driver
    from app.source_mutation.service import SourceMutationService

    _, actor, _, service, request, target, _ = editing
    destination = target / "source.py"
    original_bytes = destination.read_bytes()
    original_inode = destination.stat().st_ino
    rename = mutation_driver.rename_pinned

    def interrupted(fd, leaf):
        if leaf.endswith(".before"):
            raise RuntimeError("before original rename")
        return rename(fd, leaf)

    monkeypatch.setattr(mutation_driver, "rename_pinned", interrupted)
    with pytest.raises(RuntimeError, match="before original rename"):
        service.apply(actor, request)
    pending = service.current(actor, request)[0]
    before, _ = mutation_driver.staging_names(pending.operation_id, 0)
    backup = target / before
    destination.replace(target.parent / "preserved-approved-original.py")
    backup.write_bytes(original_bytes)
    foreign_inode = backup.stat().st_ino
    assert foreign_inode != original_inode
    monkeypatch.setattr(mutation_driver, "rename_pinned", rename)
    with pytest.raises(DomainError) as failure:
        SourceMutationService(service.app).apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_BACKUP_CONFLICT"
    assert service.current(actor, request)[0] == pending
    assert not destination.exists()
    assert backup.read_bytes() == original_bytes and backup.stat().st_ino == foreign_inode


@pytest.mark.parametrize("editing", ["modify", "delete"], indirect=True)
def test_original_identity_is_checkpointed_before_native_rename(editing, monkeypatch):
    import os

    from app.source_mutation import driver as mutation_driver

    _, actor, _, service, request, _, _ = editing
    rename = mutation_driver.rename_pinned
    observed = []

    def checked(fd, leaf):
        if leaf.endswith(".before"):
            pending = service.current(actor, request)[0]
            claim = pending.original_identities[0]
            info = os.fstat(fd)
            assert claim.change_index == 0
            assert (claim.device, claim.inode) == (info.st_dev, info.st_ino)
            checkpoint, identifier, _, metadata = service.checkpoint(actor, pending)
            assert checkpoint is not None and pending.checkpoint_id == identifier
            assert metadata["originalIdentities"] == [claim.model_dump(mode="json")]
            observed.append(claim)
        return rename(fd, leaf)

    monkeypatch.setattr(mutation_driver, "rename_pinned", checked)
    completed = service.apply(actor, request)
    assert completed.original_identities == tuple(observed) and len(observed) == 1
    assert service.apply(actor, request) == completed


def test_legacy_empty_original_claims_keep_the_serialized_record_hash(editing):
    from app.models.source_mutation import MutationRecord
    from app.self_build.policy import digest
    from app.source_mutation.service import intent_digest

    _, actor, _, service, request, _, _ = editing
    prepared = service.prepare(actor, request)
    legacy = prepared.model_dump(mode="json")
    assert "original_identities" not in legacy
    assert MutationRecord.model_validate(legacy).model_dump(mode="json") == legacy
    old_digest = digest(
        {key: value for key, value in legacy.items() if key not in {"checkpoint_id", "updated_at"}}
    )
    assert intent_digest(prepared) == old_digest


@pytest.mark.parametrize("editing", ["add", "modify"], indirect=True)
@pytest.mark.parametrize("gap", ["before_checkpoint", "before_journal_ack"])
@pytest.mark.parametrize("foreign_replacement", [False, True])
def test_source_mutation_file_ack_crash_retains_native_publication_identity(
    editing, monkeypatch, gap, foreign_replacement
):
    from app.source_mutation.service import SourceMutationService

    app, actor, _, service, request, target, _ = editing
    native_checkpoint, native_event = service.runtime.handle_authorized, service.event
    crashed = []

    def checkpoint_crash(command, *args, **kwargs):
        if (
            gap == "before_checkpoint"
            and command.state_reference.startswith("source-mutation:")
            and command.checkpoint_metadata.get("completedCount") == 1
            and command.resume_cursor.startswith("editing-")
        ):
            crashed.append(True)
            raise RuntimeError("file acknowledgement interruption")
        return native_checkpoint(command, *args, **kwargs)

    def event_crash(session, row, principal, record, phase, approval_id):
        if (
            gap == "before_journal_ack"
            and phase == "checkpoint_acknowledged"
            and record.state == "editing"
            and record.completed_count == 1
        ):
            crashed.append(True)
            raise RuntimeError("file acknowledgement interruption")
        return native_event(session, row, principal, record, phase, approval_id)

    monkeypatch.setattr(service.runtime, "handle_authorized", checkpoint_crash)
    monkeypatch.setattr(service, "event", event_crash)
    with pytest.raises(RuntimeError, match="file acknowledgement interruption"):
        service.apply(actor, request)
    assert crashed == [True]
    destination = target / ("new.py" if (target / "new.py").exists() else "source.py")
    published_inode = destination.stat().st_ino
    assert destination.read_bytes() == b"value = 2\n"
    interrupted = service.current(actor, request)[0]

    if foreign_replacement:
        replacement = target.parent / "foreign-file-ack.py"
        replacement.write_bytes(destination.read_bytes())
        replacement.replace(destination)
        foreign_inode = destination.stat().st_ino
        assert foreign_inode != published_inode

    monkeypatch.setattr(service.runtime, "handle_authorized", native_checkpoint)
    monkeypatch.setattr(service, "event", native_event)
    restarted = SourceMutationService(app)
    if foreign_replacement:
        with pytest.raises(DomainError) as failure:
            restarted.apply(actor, request)
        assert failure.value.code == "SOURCE_MUTATION_STAGE_CONFLICT"
        refused = restarted.current(actor, request)[0]
        assert refused.completed_count == 0 and refused.pending_index == 0
        assert refused.staging_inode == published_inode
        assert destination.stat().st_ino == foreign_inode
        assert destination.read_bytes() == b"value = 2\n"
    else:
        completed = restarted.apply(actor, request)
        assert completed.state == "complete" and completed.completed_count == 1
        assert completed.operation_id == interrupted.operation_id
        assert destination.stat().st_ino == published_inode
    assert interrupted.completed_count == 0 and interrupted.pending_index == 0
    assert interrupted.staging_inode == published_inode


@pytest.mark.parametrize("editing", ["modify", "delete"], indirect=True)
@pytest.mark.parametrize("boundary", ["file_checkpoint", "journal_ack"])
def test_source_mutation_original_remains_pinned_through_durable_file_ack(
    editing, monkeypatch, boundary
):
    from app.source_mutation.driver import staging_names

    _, actor, _, service, request, target, _ = editing
    native_checkpoint, native_event = service.runtime.handle_authorized, service.event
    checked = []

    def adversary(operation_id):
        before, _ = staging_names(operation_id, 0)
        backup = target / before
        inode = backup.stat().st_ino
        with pytest.raises(PermissionError):
            backup.unlink()
        with pytest.raises(PermissionError):
            backup.write_bytes(b"foreign original")
        assert backup.read_bytes() == b"value = 1\n" and backup.stat().st_ino == inode
        checked.append(inode)

    def checkpoint(command, *args, **kwargs):
        if (
            boundary == "file_checkpoint"
            and command.state_reference.startswith("source-mutation:")
            and command.checkpoint_metadata.get("completedCount") == 1
            and command.resume_cursor.startswith("editing-")
        ):
            adversary(command.checkpoint_metadata["operationId"])
        return native_checkpoint(command, *args, **kwargs)

    def event(session, row, principal, record, phase, approval_id):
        if (
            boundary == "journal_ack"
            and phase == "checkpoint_acknowledged"
            and record.state == "editing"
            and record.completed_count == 1
        ):
            adversary(record.operation_id)
        return native_event(session, row, principal, record, phase, approval_id)

    monkeypatch.setattr(service.runtime, "handle_authorized", checkpoint)
    monkeypatch.setattr(service, "event", event)
    completed = service.apply(actor, request)
    assert completed.state == "complete" and len(checked) == 1
    before, _ = staging_names(completed.operation_id, 0)
    assert (target / before).read_bytes() == b"value = 1\n"
    assert (target / before).stat().st_ino == checked[0]


def test_source_mutation_event_failure_rolls_back_intent_before_source(editing, monkeypatch):
    from app.source_mutation.repository import SourceMutationRow

    _, actor, _, service, request, target, _ = editing
    native = service.repository.leases._add_event

    def failed(*args, **kwargs):
        native(*args, **kwargs)
        raise RuntimeError("event append failed")

    monkeypatch.setattr(service.repository.leases, "_add_event", failed)
    with pytest.raises(RuntimeError):
        service.apply(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    with service.repository.sessions() as session:
        assert session.get(SourceMutationRow, request.editing_record_id) is None


def test_source_mutation_revocation_at_original_rename_preserves_original(editing, monkeypatch):
    from app.models.identity import AssignPermissionRequest
    from app.source_mutation import driver as mutation_driver

    app, actor, _, service, request, target, scope = editing
    native = mutation_driver.staging_file
    from contextlib import contextmanager

    @contextmanager
    def revoked(*args, **kwargs):
        with native(*args, **kwargs) as result:
            yield result
        app.state.identity_service.assign_permission(
            actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
        )

    monkeypatch.setattr(mutation_driver, "staging_file", revoked)
    with pytest.raises(DomainError):
        service.apply(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_source_mutation_journal_blocks_destructive_downgrade(editing):
    _, actor, _, service, request, _, _ = editing
    service.prepare(actor, request)
    config = migration_config(
        Path(service.app.state.settings.database_url.removeprefix("sqlite:///"))
    )
    with pytest.raises(RuntimeError, match="source mutation recovery evidence"):
        command.downgrade(config, "20261012_source_plans")


def test_source_mutation_expired_exact_approval_is_not_authority(editing):
    from datetime import UTC

    _, actor, _, service, request, target, _ = editing
    with service.repository.leases._write() as session:
        event = session.get(AuditEventRow, request.approval_id)
        event.payload = event.payload | {
            "payload": event.payload["payload"]
            | {"expiresAt": (datetime.now(UTC) - timedelta(seconds=1)).isoformat()}
        }
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_APPROVAL_REQUIRED"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_source_mutation_operator_revocation_invalidates_persisted_grant(editing):
    app, actor, operator, service, request, target, scope = editing
    app.state.identity_service.assign_permission(
        operator.actor_id, AssignPermissionRequest(effect="deny", **scope)
    )
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_PERMISSION_DENIED"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_source_mutation_mismatched_native_checkpoint_blocks_pending_recovery(editing, monkeypatch):
    _, actor, _, service, request, target, _ = editing
    record = service.prepare(actor, request)
    service.acknowledge(actor, request, record)
    checkpoints = service.runtime.checkpoints_authorized(record.plan.runtime_run_id, actor)
    actual = [
        item
        for item in checkpoints
        if item.state_reference == "source-mutation:" + record.operation_id
    ][0]
    altered = actual.model_copy(update={"resume_cursor": "foreign-cursor"})
    monkeypatch.setattr(
        service.runtime,
        "checkpoints_authorized",
        lambda *args: tuple(altered if item == actual else item for item in checkpoints),
    )
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_CHECKPOINT_INVALID"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_source_mutation_database_failures_never_expose_bound_source_or_lease(editing, monkeypatch):
    from sqlalchemy.exc import StatementError

    _, actor, _, service, request, target, _ = editing

    def failed(*args):
        raise StatementError(
            "private source",
            "INSERT",
            {"source": "secret-value", "lease": request.lease_token},
            RuntimeError("secret-value"),
        )

    monkeypatch.setattr(service, "prepare", failed)
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_STORAGE_FAILED"
    assert failure.value.__suppress_context__
    assert "secret-value" not in str(failure.value) and request.lease_token not in str(
        failure.value
    )
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_source_mutation_unpersisted_runtime_ack_never_grants_file_effects(editing, monkeypatch):
    _, actor, _, service, request, target, _ = editing
    monkeypatch.setattr(service.runtime, "handle_authorized", lambda *args, **kwargs: None)
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_CHECKPOINT_INVALID"
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    assert service.current(actor, request)[0].checkpoint_id is None


def test_source_mutation_renewed_grant_retains_original_reference_and_audits_current_authority(
    editing,
):
    from app.models.source_mutation import ApproveSourceMutation

    _, actor, operator, service, request, _, _ = editing
    pending = service.prepare(actor, request)
    renewed = service.approve(
        operator,
        ApproveSourceMutation(
            editing_record_id=request.editing_record_id,
            expected_plan_hash=request.expected_plan_hash,
        ),
    )
    assert renewed.approval_id != pending.original_approval_id
    result = service.apply(actor, request.model_copy(update={"approval_id": renewed.approval_id}))
    assert result.original_approval_id == request.approval_id
    with service.repository.sessions() as session:
        events = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "self_build.source_mutation.phase_recorded"
                )
            )
        )
        assert events and all(
            event.payload["payload"]["authorizationApprovalId"] == renewed.approval_id
            for event in events
        )


@pytest.fixture
def creation(git_workspace, native_approval_window):
    app, actor, operator, git, reservation, inspect_request, root, _ = git_workspace
    observed = git.inspect(actor, reservation.workspace_id, inspect_request)
    runtime = app.state.agent_runtime_service
    snapshot = runtime.read_run_authorized("run-1", actor)
    beginning = runtime.handle_authorized(
        BeginAttemptCommand(
            run_id="run-1",
            command_id="begin-create",
            expected_run_version=snapshot.version,
            timestamp=ts(3),
            executor_reference=inspect_request.worker_id,
        ),
        actor,
    )
    runtime.handle_authorized(
        StartAttemptCommand(
            run_id="run-1",
            command_id="start-create",
            expected_run_version=beginning.snapshot.version,
            timestamp=ts(4),
            attempt_id=beginning.snapshot.active_attempt_id,
        ),
        actor,
    )
    permission = app.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_build.workspace.materialize",
            display_name="Materialize owned workspace",
            resource_type="task",
            action="materialize",
        ),
    )
    scope = dict(
        permission_id=permission.id, resource_type="task", resource_id=reservation.plan.task_id
    )
    for principal in (actor, operator):
        app.state.identity_service.assign_permission(
            principal.actor_id, AssignPermissionRequest(effect="allow", **scope)
        )
    service = WorkspaceCreationService(app)
    plan = service.preview(actor, reservation.workspace_id, observed.inspection_id)
    approval = service.approve(
        operator,
        ApproveWorkspaceCreation(
            workspace_id=reservation.workspace_id,
            inspection_id=observed.inspection_id,
            **native_approval_window,
            expected_plan_hash=plan.plan_hash,
        ),
    )
    request = CreateWorkspaceRequest(
        inspection_id=observed.inspection_id,
        expected_plan_hash=plan.plan_hash,
        approval_id=approval.approval_id,
        worker_id=inspect_request.worker_id,
        lease_token=inspect_request.lease_token,
    )
    return app, actor, operator, service, reservation.workspace_id, request, scope


@pytest.mark.parametrize("git_workspace", [39], indirect=True)
def test_grouped_checkout_requires_distinct_consent_and_recovers_partial_group(
    creation, monkeypatch
):
    from app.self_build import materialization

    app, actor, operator, native, workspace_id, original, _ = creation
    grouped = WorkspaceCreationService(app, checkpoint_interval="group_32")
    plan = grouped.preview(actor, workspace_id, original.inspection_id)
    assert plan.plan_hash != original.expected_plan_hash
    with pytest.raises(DomainError, match="Creation authority changed"):
        grouped.prepare(actor, workspace_id, original)
    approval = grouped.approve(
        operator,
        ApproveWorkspaceCreation(
            workspace_id=workspace_id,
            inspection_id=original.inspection_id,
            expected_plan_hash=plan.plan_hash,
        ),
    )
    request = original.model_copy(
        update=dict(expected_plan_hash=plan.plan_hash, approval_id=approval.approval_id)
    )
    with pytest.raises(DomainError, match="Creation authority changed"):
        native.prepare(actor, workspace_id, request)
    written = []
    original_write = materialization.write_file

    def interrupt(driver, checkout, private, path, content):
        original_write(driver, checkout, private, path, content)
        written.append(checkout.path / path)
        if len(written) == 37:
            raise RuntimeError("lost before grouped checkpoint")

    with monkeypatch.context() as patch, pytest.raises(RuntimeError, match="lost before grouped"):
        patch.setattr(materialization, "write_file", interrupt)
        grouped.create(actor, workspace_id, request)
    record = grouped.read(actor, workspace_id)
    assert record.completed_file_count == 32 and record.checkpoint_id
    identities = [path.stat().st_ino for path in written]
    restarted = WorkspaceCreationService(app)
    assert restarted.preview(actor, workspace_id, original.inspection_id) == plan
    ready = restarted.create(actor, workspace_id, request)
    assert ready.state == "ready" and ready.completed_file_count == 39
    assert [path.stat().st_ino for path in written] == identities
    assert [
        item.resume_cursor
        for item in restarted.runtime.checkpoints_authorized(plan.workspace.runtime_run_id, actor)
    ] == ["prepared", "git_created", "materializing-32", "materializing-39", "ready"]


@pytest.mark.parametrize("identity", ["digest", "path"])
def test_source_mutation_changed_git_tool_refuses_before_intent_and_files(editing, identity):
    from app.source_mutation.repository import SourceMutationRow

    app, actor, _, service, request, target, _ = editing
    if identity == "digest":
        app.state.settings.self_build_git_sha256 = "0" * 64
    else:
        app.state.settings.self_build_git_executable = (
            app.state.settings.self_build_git_executable.swapcase()
        )
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_TOOL_CHANGED"
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    with service.repository.sessions() as session:
        assert session.get(SourceMutationRow, request.editing_record_id) is None


def test_native_preparation_checkpoint_and_outbox_are_replayable_without_files(creation):
    app, actor, _, service, workspace_id, request, _ = creation
    result = service.prepare(actor, workspace_id, request)
    assert result.state == "prepared" and result.completed_file_count == 0
    assert result.checkpoint_id and service.prepare(actor, workspace_id, request) == result
    assert WorkspaceCreationService(app).read(actor, workspace_id) == result
    checkpoints = app.state.agent_runtime_service.checkpoints_authorized("run-1", actor)
    assert len(checkpoints) == 1 and checkpoints[0].checkpoint_id == result.checkpoint_id
    with app.state.repository.session_factory() as session:
        private = session.get(DevelopmentWorkspaceRow, workspace_id).creation_json
        # Existing approvals, ownership files and checkpoint digests all bind
        # the historical plan shape, which has no default cadence field.
        assert "checkpoint_interval" not in private["record"]["plan"]
        assert checkpoints[0].integrity_digest == "sha256:" + private["digest"]
        events = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "self_build.workspace_creation.prepared"
                )
            )
        )
        assert len(events) == 1
        outbox = session.scalar(
            select(OutboxEventRow).where(
                OutboxEventRow.event_type == "self_build.workspace_creation.prepared"
            )
        )
        assert outbox and outbox.sequence_number == events[0].sequence_number
        assert private["nonce"] not in json.dumps(
            [event.payload for event in session.scalars(select(AuditEventRow))]
        )
    assert request.lease_token not in result.model_dump_json()
    policy = service.workspace.policies.get("jarvis")
    assert list(Path(policy.worktree_root).iterdir()) == []


def test_crash_after_intent_before_checkpoint_recovers_same_operation(creation, monkeypatch):
    app, actor, _, service, workspace_id, request, _ = creation
    native = service.runtime.handle_authorized

    def crashed(*args, **kwargs):
        raise RuntimeError("crash before native checkpoint")

    monkeypatch.setattr(service.runtime, "handle_authorized", crashed)
    with pytest.raises(RuntimeError, match="crash"):
        service.prepare(actor, workspace_id, request)
    pending = service.read(actor, workspace_id)
    assert pending.checkpoint_id is None
    monkeypatch.setattr(service.runtime, "handle_authorized", native)
    restored = WorkspaceCreationService(app).prepare(actor, workspace_id, request)
    assert (
        restored.operation_id == pending.operation_id
        and restored.ownership_digest == pending.ownership_digest
    )
    assert (
        restored.checkpoint_id and len(service.runtime.checkpoints_authorized("run-1", actor)) == 1
    )


def test_crash_after_checkpoint_before_ack_reuses_native_checkpoint(creation, monkeypatch):
    app, actor, _, service, workspace_id, request, _ = creation
    native = service.runtime.handle_authorized

    def crashed_after(*args, **kwargs):
        native(*args, **kwargs)
        raise RuntimeError("crash after native checkpoint")

    monkeypatch.setattr(service.runtime, "handle_authorized", crashed_after)
    with pytest.raises(RuntimeError, match="crash"):
        service.prepare(actor, workspace_id, request)
    pending = service.read(actor, workspace_id)
    assert pending.checkpoint_id is None
    checkpoints = service.runtime.checkpoints_authorized("run-1", actor)
    assert len(checkpoints) == 1
    monkeypatch.setattr(service.runtime, "handle_authorized", native)
    recovered = WorkspaceCreationService(app).prepare(actor, workspace_id, request)
    assert (
        recovered.operation_id == pending.operation_id
        and recovered.checkpoint_id == checkpoints[0].checkpoint_id
    )
    assert len(service.runtime.checkpoints_authorized("run-1", actor)) == 1


@pytest.mark.parametrize("boundary", ["plan", "approval", "lease", "stop", "permission", "expired"])
def test_revoked_creation_authority_never_persists_intent(creation, boundary, monkeypatch):
    app, actor, _, service, workspace_id, request, scope = creation
    if boundary == "plan":
        request = request.model_copy(update={"expected_plan_hash": "0" * 64})
    elif boundary == "approval":
        request = request.model_copy(update={"approval_id": "unknown-approval"})
    elif boundary == "lease":
        request = request.model_copy(update={"lease_token": "wrong-lease"})
    elif boundary == "permission":
        app.state.identity_service.assign_permission(
            actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
        )
    elif boundary == "stop":
        with service.repository.leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    else:
        from app.self_build import creation_service

        class ExpiredClock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime.now(tz) + timedelta(seconds=1000)

        monkeypatch.setattr(creation_service, "datetime", ExpiredClock)
    expected = {
        "plan": "SELF_BUILD_PLAN_CHANGED",
        "approval": "SELF_BUILD_APPROVAL_REQUIRED",
        "lease": "TASK_LEASE_LOST",
        "stop": "EMERGENCY_STOP_ACTIVE",
        "permission": "SELF_BUILD_CREATION_PERMISSION_DENIED",
        "expired": "SELF_BUILD_APPROVAL_REQUIRED",
    }
    with pytest.raises(DomainError) as failure:
        service.prepare(actor, workspace_id, request)
    assert failure.value.code == expected[boundary]
    with app.state.repository.session_factory() as session:
        assert session.get(DevelopmentWorkspaceRow, workspace_id).creation_json is None


@pytest.mark.parametrize("method", ["prepare", "create"])
def test_disabled_remote_operator_rejects_persisted_approval_without_effects(creation, method):
    app, actor, _, service, workspace_id, request, _ = creation
    del app.state.remote_control_service
    with pytest.raises(DomainError) as failure:
        getattr(service, method)(actor, workspace_id, request)
    assert failure.value.code == "SELF_BUILD_APPROVAL_UNAVAILABLE"
    assert service.runtime.checkpoints_authorized("run-1", actor) == []
    with app.state.repository.session_factory() as session:
        assert session.get(DevelopmentWorkspaceRow, workspace_id).creation_json is None


def test_private_intent_tampering_blocks_recovery(creation):
    app, actor, _, service, workspace_id, request, _ = creation
    service.prepare(actor, workspace_id, request)
    with service.repository.leases._write() as session:
        row = session.get(DevelopmentWorkspaceRow, workspace_id)
        row.creation_json = row.creation_json | {"nonce": "0" * 64}
    with pytest.raises(DomainError) as failure:
        service.prepare(actor, workspace_id, request)
    assert failure.value.code == "SELF_BUILD_CREATION_RECORD_INVALID"


def test_creation_migration_refuses_to_discard_private_intent(creation):
    app, actor, _, service, workspace_id, request, _ = creation
    service.prepare(actor, workspace_id, request)
    config = migration_config(Path(app.state.engine.url.database))
    with pytest.raises(RuntimeError, match="Export workspace creation intent"):
        command.downgrade(config, "20261006_12")
    assert service.read(actor, workspace_id).checkpoint_id


def test_application_restart_preserves_native_intent_and_checkpoint(creation):
    from app.main import create_app

    app, actor, _, service, workspace_id, request, _ = creation
    result = service.prepare(actor, workspace_id, request)
    restarted = create_app(delay_ms=1, database_url=str(app.state.engine.url))
    try:
        # Historical read remains available with mutation disabled by default.
        assert not restarted.state.settings.self_build_enabled
        assert WorkspaceCreationService(restarted).read(actor, workspace_id) == result
    finally:
        restarted.state.engine.dispose()


def test_revocation_inside_checkpoint_commit_guard_leaves_no_checkpoint(creation, monkeypatch):
    app, actor, _, service, workspace_id, request, scope = creation
    native = service.runtime.handle_authorized

    def revoked_before_commit(*args, **kwargs):
        app.state.identity_service.assign_permission(
            actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
        )
        return native(*args, **kwargs)

    monkeypatch.setattr(service.runtime, "handle_authorized", revoked_before_commit)
    with pytest.raises(DomainError) as failure:
        service.prepare(actor, workspace_id, request)
    assert failure.value.code == "SELF_BUILD_CREATION_PERMISSION_DENIED"
    pending = service.read(actor, workspace_id)
    assert pending.checkpoint_id is None
    assert len(service.runtime.checkpoints_authorized("run-1", actor)) == 0
    assert list(Path(service.workspace.policies.get("jarvis").worktree_root).iterdir()) == []


def test_unacknowledged_native_checkpoint_mismatch_blocks_recovery(creation, monkeypatch):
    from app.models.agent_runtime import AgentRunCheckpoint

    app, actor, _, service, workspace_id, request, _ = creation
    result = service.prepare(actor, workspace_id, request)
    checkpoint = service.runtime.checkpoints_authorized("run-1", actor)[0]
    corrupted = AgentRunCheckpoint.model_validate(
        checkpoint.model_dump() | {"resume_cursor": "invented"}
    )
    monkeypatch.setattr(service.runtime, "checkpoints_authorized", lambda *args: (corrupted,))
    with pytest.raises(DomainError) as failure:
        service.prepare(actor, workspace_id, request)
    assert failure.value.code == "SELF_BUILD_CREATION_CHECKPOINT_INVALID"
    with app.state.repository.session_factory() as session:
        assert (
            session.get(DevelopmentWorkspaceRow, workspace_id).creation_json["record"][
                "checkpoint_id"
            ]
            == result.checkpoint_id
        )


@pytest.mark.parametrize("gap", ["before_checkpoint", "acknowledged"])
def test_preparation_invalidates_prior_abandonment_approval(creation, gap, monkeypatch):
    from app.models.self_build import AbandonWorkspaceRequest, ApproveWorkspaceAbandonRequest

    app, actor, operator, service, workspace_id, request, _ = creation
    workspace = app.state.self_build_workspace_service
    prior = workspace.preview_abandon(actor, workspace_id)
    assert prior.creation_intent_digest is None
    approval = workspace.approve_abandon(
        operator,
        ApproveWorkspaceAbandonRequest(
            workspace_id=workspace_id, expected_plan_hash=prior.plan_hash
        ),
    )
    abandonment = AbandonWorkspaceRequest(
        expected_version=1,
        expected_plan_hash=prior.plan_hash,
        approval_id=approval.approval_id,
        worker_id=request.worker_id,
        lease_token=request.lease_token,
    )
    if gap == "before_checkpoint":

        def crash(*args, **kwargs):
            raise RuntimeError("crash before native checkpoint")

        monkeypatch.setattr(service.runtime, "handle_authorized", crash)
        with pytest.raises(RuntimeError, match="crash before native checkpoint"):
            service.prepare(actor, workspace_id, request)
    else:
        service.prepare(actor, workspace_id, request)
    current = workspace.preview_abandon(actor, workspace_id)
    assert current.creation_intent_digest is not None and current.plan_hash != prior.plan_hash
    with pytest.raises(DomainError) as failure:
        workspace.abandon(actor, workspace_id, abandonment)
    assert failure.value.code == "SELF_BUILD_PLAN_CHANGED"
    assert workspace.read(actor, workspace_id).state == "reserved"
    with app.state.repository.session_factory() as session:
        private = session.get(DevelopmentWorkspaceRow, workspace_id).creation_json
    fresh = workspace.approve_abandon(
        operator,
        ApproveWorkspaceAbandonRequest(
            workspace_id=workspace_id, expected_plan_hash=current.plan_hash
        ),
    )
    result = workspace.abandon(
        actor,
        workspace_id,
        abandonment.model_copy(
            update={"expected_plan_hash": current.plan_hash, "approval_id": fresh.approval_id}
        ),
    )
    assert result.state == "abandoned"
    with app.state.repository.session_factory() as session:
        assert session.get(DevelopmentWorkspaceRow, workspace_id).creation_json == private


def test_native_creation_ready_checkpoints_and_replay_preserve_primary(creation):
    app, actor, _, service, workspace_id, request, _ = creation
    policy = service.workspace.policies.get("jarvis")
    primary = Path(policy.primary_root)
    index = (primary / ".git/index").read_bytes()
    result = service.create(actor, workspace_id, request)
    assert result.state == "ready"
    assert result.completed_file_count == result.plan.file_count
    assert result.registration_digest and result.source_digest and result.checkpoint_id
    assert WorkspaceCreationService(app).read(actor, workspace_id) == result
    assert WorkspaceCreationService(app).create(actor, workspace_id, request) == result
    checkpoints = service.runtime.checkpoints_authorized("run-1", actor)
    assert {item.resume_cursor for item in checkpoints} == {
        "prepared",
        "git_created",
        "materializing-1",
        "ready",
    }
    assert (primary / ".git/index").read_bytes() == index
    target = Path(policy.worktree_root) / workspace_id
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    assert (target / ".jarvis-workspace.json").is_file()


@pytest.mark.parametrize("phase", ["git_created", "materializing-1", "ready"])
def test_native_creation_checkpoint_crash_resumes_same_owned_effects(creation, monkeypatch, phase):
    app, actor, _, service, workspace_id, request, _ = creation
    native = service.runtime.handle_authorized

    def crash(command, *args, **kwargs):
        result = native(command, *args, **kwargs)
        if getattr(command, "resume_cursor", None) == phase:
            raise RuntimeError("after native phase before acknowledgement")
        return result

    monkeypatch.setattr(service.runtime, "handle_authorized", crash)
    with pytest.raises(RuntimeError, match="before acknowledgement"):
        service.create(actor, workspace_id, request)
    pending = service.read(actor, workspace_id)
    assert pending.checkpoint_id is None
    original_operation = pending.operation_id
    assert "checkpoint_interval" not in pending.plan.model_dump(mode="json")
    monkeypatch.setattr(service.runtime, "handle_authorized", native)
    # Readers with the new setting still resume the acknowledged old plan.
    restarted = WorkspaceCreationService(app, checkpoint_interval="group_32")
    assert restarted.preview(actor, workspace_id, request.inspection_id) == pending.plan
    result = restarted.create(actor, workspace_id, request)
    assert result.state == "ready" and result.operation_id == original_operation
    assert result.plan.plan_hash == request.expected_plan_hash
    assert result.ownership_digest == pending.ownership_digest
    assert len(service.runtime.checkpoints_authorized("run-1", actor)) == 4


def test_checkout_admission_refuses_before_effects_or_intent_and_preserves_authority(
    creation, monkeypatch
):
    app, actor, _, producer, workspace_id, request, _ = creation
    service = app.state.self_build_creation_service
    assert service.preview(actor, workspace_id, request.inspection_id) == producer.preview(
        actor, workspace_id, request.inspection_id
    )
    # This is an admission-only test. No platform process or file effect runs.
    monkeypatch.setattr(checkout_driver, "supports_mutation", lambda: True)

    def forbidden(*args, **kwargs):
        pytest.fail("busy checkout admission reached the native producer")

    monkeypatch.setattr(WorkspaceCreationService, "create", forbidden)
    checkpoints = service.runtime.checkpoints_authorized("run-1", actor)
    competing = WorkspaceCreationSlots(service.repository.sessions, maximum=1)
    with competing.hold():
        with pytest.raises(DomainError) as invalid:
            service.create(
                actor, workspace_id, request.model_copy(update={"approval_id": "missing"})
            )
        assert invalid.value.code == "SELF_BUILD_APPROVAL_REQUIRED"
        with pytest.raises(DomainError) as busy:
            service.create(actor, workspace_id, request)
        assert busy.value.code == "SELF_BUILD_GIT_CREATION_CAPACITY_BUSY"
        assert busy.value.status_code == 429
        assert service.slots.occupied(service.slots.clock()) == 1
    assert service.slots.occupied(service.slots.clock()) == 0
    assert service.runtime.checkpoints_authorized("run-1", actor) == checkpoints
    with service.repository.sessions() as session:
        assert session.get(DevelopmentWorkspaceRow, workspace_id).creation_json is None


def test_checkout_capacity_quarantines_unacknowledged_process_exit(workspace, monkeypatch):
    app, *_ = workspace
    slots = app.state.self_build_creation_service.slots
    with pytest.raises(TimeoutExpired), slots.hold():
        raise TimeoutExpired("inert Git process", timeout=5)
    future = slots.clock() + timedelta(hours=1)
    monkeypatch.setattr(slots, "clock", lambda: future)
    assert slots.occupied(future) == 1
    with pytest.raises(DomainError) as busy, slots.hold():
        pytest.fail("live API process custody was reclaimed after expiry")
    assert busy.value.code == "SELF_BUILD_GIT_CREATION_CAPACITY_BUSY"


def test_checkout_capacity_retries_settled_cleanup_and_does_not_mask_result(workspace, monkeypatch):
    app, *_ = workspace
    slots = app.state.self_build_creation_service.slots
    observation_slots = app.state.github_observation_slots
    observation = observation_slots.try_acquire(30)
    assert observation is not None
    observation_slots.start(observation, 30)

    def unavailable(claim):
        raise CapacityUnavailable

    try:
        with monkeypatch.context() as patch:
            patch.setattr(slots, "release_settled", unavailable)
            with slots.hold():
                assert slots.occupied(slots.clock()) == 1
            assert slots.occupied(slots.clock()) == 1
        with slots.hold():
            assert slots.occupied(slots.clock()) == 1
            assert observation_slots.occupied(observation_slots.clock()) == 1
        assert slots.occupied(slots.clock()) == 0
    finally:
        observation_slots.release_settled(observation)


def test_production_http_creation_requires_separate_operator_and_returns_native_ready(
    creation, monkeypatch
):
    from app.self_build.git_operator_router import router

    app, actor, _, _, workspace_id, request, _ = creation
    # Fixture enables remote access after create_app; production startup registers
    # this router only when remote_control_enabled is configured at startup.
    app.include_router(router)
    slots = app.state.self_build_creation_service.slots
    create = checkout_driver.CheckoutDriver.create

    def admitted(driver, *args):
        assert slots.occupied(slots.clock()) == 1
        return create(driver, *args)

    monkeypatch.setattr(checkout_driver.CheckoutDriver, "create", admitted)
    actor_headers = {"X-Jarvis-Actor-Id": actor.actor_id}
    with TestClient(app, base_url="https://testserver") as client:
        preview = client.post(
            f"/api/self-build/workspaces/{workspace_id}/creation/preview",
            headers=actor_headers,
            json={"inspection_id": request.inspection_id},
        )
        assert preview.status_code == 200
        approval_body = dict(
            workspace_id=workspace_id,
            inspection_id=request.inspection_id,
            expected_plan_hash=preview.json()["data"]["plan_hash"],
        )
        denied = client.post(
            "/api/remote/self-build/workspace-creation/approve",
            headers=actor_headers,
            json=approval_body,
        )
        assert denied.status_code == 401
        approved = client.post(
            "/api/remote/self-build/workspace-creation/approve",
            headers={"Authorization": "Bearer " + "x" * 48},
            json=approval_body,
        )
        assert approved.status_code == 200
        current_request = request.model_copy(
            update={"approval_id": approved.json()["data"]["approval_id"]}
        )
        result = client.post(
            f"/api/self-build/workspaces/{workspace_id}/creation",
            headers=actor_headers,
            json=current_request.model_dump(mode="json"),
        )
        assert result.status_code == 200, result.text
        assert result.json()["data"]["state"] == "ready"
        assert slots.occupied(slots.clock()) == 0
        with slots.hold():
            observed = client.get(
                f"/api/self-build/workspaces/{workspace_id}/creation", headers=actor_headers
            )
        assert observed.status_code == 200 and observed.json()["data"] == result.json()["data"]
    schema = app.openapi()
    assert "WorkspaceCreationPlan" in schema["components"]["schemas"]
    assert "WorkspaceCreationRecord" in schema["components"]["schemas"]


def test_legacy_prepared_projection_remains_readable_after_schema_extension(creation):
    from app.self_build.creation_service import persisted_intent_digest
    from app.self_build.policy import digest

    _, actor, _, service, workspace_id, request, _ = creation
    service.prepare(actor, workspace_id, request)
    with service.repository.leases._write() as session:
        row = session.get(DevelopmentWorkspaceRow, workspace_id)
        private = dict(row.creation_json)
        raw = dict(private["record"])
        raw.pop("registration_digest")
        raw.pop("source_digest")
        raw["checkpoint_id"] = None
        plan = dict(raw["plan"])
        for field in (
            "mutation_platform",
            "maximum_initial_metadata_nodes",
            "metadata_growth_reserve",
        ):
            plan.pop(field)
        plan["plan_hash"] = digest(
            {key: value for key, value in plan.items() if key != "plan_hash"}
        )
        raw["plan"] = plan
        raw["ownership_digest"] = digest(
            dict(
                workspaceId=workspace_id,
                operationId=raw["operation_id"],
                planHash=plan["plan_hash"],
                nonce=private["nonce"],
            )
        )
        private.update(record=raw, digest=persisted_intent_digest(raw, private["nonce"]))
        row.creation_json = private
    historical = service.read(actor, workspace_id)
    assert historical.state == "prepared" and historical.checkpoint_id is None
    with pytest.raises(DomainError) as failure:
        service.create(actor, workspace_id, request)
    assert failure.value.code == "SELF_BUILD_CREATION_CONFLICT"


def test_revocation_after_registration_preserves_effects_without_ready(creation, monkeypatch):
    _, actor, _, service, workspace_id, request, _ = creation
    transition = service.transition

    def stopped(actor, workspace_id, request, previous, **changes):
        if changes.get("state") == "git_created":
            with service.repository.leases._write() as session:
                session.get(SystemStateRow, 1).emergency_stop = True
        return transition(actor, workspace_id, request, previous, **changes)

    monkeypatch.setattr(service, "transition", stopped)
    with pytest.raises(DomainError) as failure:
        service.create(actor, workspace_id, request)
    assert failure.value.code == "EMERGENCY_STOP_ACTIVE"
    policy = service.workspace.policies.get("jarvis")
    target = Path(policy.worktree_root) / workspace_id
    assert (target / ".git").is_file() and not (target / "source.py").exists()
    assert service.read(actor, workspace_id).state == "prepared"


@pytest.mark.parametrize("after_native", [False, True])
def test_renewed_exact_operator_approval_recovers_original_preparation(
    creation, monkeypatch, after_native
):
    from app.self_build import creation_service

    _, actor, operator, service, workspace_id, request, _ = creation
    native = service.runtime.handle_authorized

    def crash(*args, **kwargs):
        if after_native:
            native(*args, **kwargs)
        raise RuntimeError("checkpoint crash gap")

    monkeypatch.setattr(service.runtime, "handle_authorized", crash)
    with pytest.raises(RuntimeError, match="crash gap"):
        service.prepare(actor, workspace_id, request)
    pending = service.read(actor, workspace_id)
    with service.repository.sessions() as session:
        original_private = dict(session.get(DevelopmentWorkspaceRow, workspace_id).creation_json)

    class ExpiredClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(seconds=1000)

    monkeypatch.setattr(creation_service, "datetime", ExpiredClock)
    with pytest.raises(DomainError) as failure:
        service.prepare(actor, workspace_id, request)
    assert failure.value.code == "SELF_BUILD_APPROVAL_REQUIRED"
    renewed = service.approve(
        operator,
        ApproveWorkspaceCreation(
            workspace_id=workspace_id,
            inspection_id=request.inspection_id,
            expected_plan_hash=request.expected_plan_hash,
        ),
    )
    monkeypatch.setattr(service.runtime, "handle_authorized", native)
    recovered = service.prepare(
        actor, workspace_id, request.model_copy(update={"approval_id": renewed.approval_id})
    )
    assert recovered.operation_id == pending.operation_id
    assert recovered.approval_id == pending.approval_id != renewed.approval_id
    assert (
        recovered.checkpoint_id and len(service.runtime.checkpoints_authorized("run-1", actor)) == 1
    )
    with service.repository.sessions() as session:
        current = session.get(DevelopmentWorkspaceRow, workspace_id).creation_json
        assert current["digest"] == original_private["digest"]
        assert current["nonce"] == original_private["nonce"]


@pytest.mark.parametrize("git_workspace", ["empty"], indirect=True)
def test_native_empty_base_has_complete_verified_ready_checkpoint(creation):
    _, actor, _, service, workspace_id, request, _ = creation
    result = service.create(actor, workspace_id, request)
    assert result.state == "ready" and result.completed_file_count == result.plan.file_count == 0
    assert result.source_digest and result.registration_digest and result.checkpoint_id
    assert {
        item.resume_cursor for item in service.runtime.checkpoints_authorized("run-1", actor)
    } == {"prepared", "git_created", "ready"}
    policy = service.workspace.policies.get("jarvis")
    assert {path.name for path in (Path(policy.worktree_root) / workspace_id).iterdir()} == {
        ".git",
        ".jarvis-workspace.json",
    }


def test_final_artifacts_remain_deny_write_pinned_through_native_ready_publication(
    creation, monkeypatch
):
    _, actor, _, service, workspace_id, request, _ = creation
    policy = service.workspace.policies.get("jarvis")
    target = Path(policy.worktree_root) / workspace_id
    index = Path(policy.primary_root) / ".git/worktrees" / workspace_id / "index"
    owner = Path(policy.worktree_root) / (".jarvis-owner-" + workspace_id) / "owner.json"
    native = service.runtime.handle_authorized
    blocked = []

    def guarded(command, *args, **kwargs):
        if getattr(command, "resume_cursor", None) == "ready":
            for path in (
                target / "source.py",
                target / ".git",
                target / ".jarvis-workspace.json",
                index,
                owner,
            ):
                with pytest.raises(PermissionError):
                    with path.open("r+b") as stream:
                        stream.write(b"foreign")
                blocked.append(path.name)
        return native(command, *args, **kwargs)

    monkeypatch.setattr(service.runtime, "handle_authorized", guarded)
    result = service.create(actor, workspace_id, request)
    assert result.state == "ready" and len(blocked) == 5
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    # Publication releases every pin; later operator changes are separate effects.
    with (target / "source.py").open("r+b") as stream:
        stream.write(b"value = 2\n")


def test_finalization_recovery_reverifies_files_before_acknowledging_ready(creation, monkeypatch):
    _, actor, _, service, workspace_id, request, _ = creation
    native = service.runtime.handle_authorized

    def crash(command, *args, **kwargs):
        result = native(command, *args, **kwargs)
        if getattr(command, "resume_cursor", None) == "ready":
            raise RuntimeError("native ready before projection ack")
        return result

    monkeypatch.setattr(service.runtime, "handle_authorized", crash)
    with pytest.raises(RuntimeError, match="projection ack"):
        service.create(actor, workspace_id, request)
    target = Path(service.workspace.policies.get("jarvis").worktree_root) / workspace_id
    (target / "source.py").write_bytes(b"value = 9\n")
    monkeypatch.setattr(service.runtime, "handle_authorized", native)
    with pytest.raises(DomainError) as failure:
        service.create(actor, workspace_id, request)
    assert failure.value.code == "SELF_BUILD_MATERIALIZATION_CONFLICT"
    assert service.read(actor, workspace_id).state == "finalizing"
    assert (target / "source.py").read_bytes() == b"value = 9\n"


@pytest.mark.parametrize("field", ["original_approval_id", "plan", "operation_id", "created_at"])
def test_source_mutation_transition_preserves_original_references(editing, field):
    from app.source_mutation.repository import SourceMutationRow

    _, actor, _, service, request, target, _ = editing
    previous = service.prepare(actor, request)
    with pytest.raises(DomainError) as failure:
        service.transition(actor, request, previous, **{field: "foreign"})
    assert failure.value.code == "SOURCE_MUTATION_TRANSITION_INVALID"
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    with service.repository.sessions() as session:
        assert (
            service.intent(
                session.get(SourceMutationRow, request.editing_record_id), previous.plan, session
            )
            == previous
        )


def test_source_mutation_coherently_rehashed_foreign_original_approval_refuses(editing):
    from app.source_mutation.repository import SourceMutationRow
    from app.source_mutation.service import intent_digest

    _, actor, _, service, request, target, _ = editing
    previous = service.prepare(actor, request)
    changed = previous.model_copy(update={"original_approval_id": "foreign"})
    with service.repository.leases._write() as session:
        row = session.get(SourceMutationRow, request.editing_record_id)
        row.payload = changed.model_dump(mode="json")
        row.integrity_digest = intent_digest(changed)
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_INTENT_INVALID"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


@pytest.mark.parametrize(
    "field", ["operationId", "checkpointId", "intentDigest", "task_id", "missing_event"]
)
def test_history_requires_exact_creation_acknowledgement_audit(editing, field):
    app, actor, _, service, request, _, _ = editing
    service.prepare(actor, request)
    with service.repository.leases._write() as session:
        event = session.scalar(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == "self_build.workspace_creation.checkpoint_acknowledged"
            )
            .order_by(AuditEventRow.sequence_number.desc())
        )
        if field == "missing_event":
            event.event_type = "fixture.unrelated"
        elif field == "task_id":
            event.task_id = None
        else:
            event.payload = event.payload | {
                "payload": event.payload["payload"] | {field: "foreign"}
            }
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_CREATION_CHECKPOINT_INVALID"


def test_protected_complete_history_survives_stop_without_claiming_current_source(editing):
    app, actor, _, service, request, _, _ = editing
    completed = service.apply(actor, request)
    with service.repository.leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.record == completed
    assert result.native_checkpoint_present and result.journal_checkpoint_acknowledged
    assert not result.execution_authorized and not result.current_source_measured
    assert "value =" not in result.model_dump_json()
    assert request.lease_token not in result.model_dump_json()


def test_pending_unacknowledged_history_does_not_write_or_grant_execution(editing, monkeypatch):
    from app.source_mutation.driver import SourceMutationDriver

    app, actor, _, service, request, target, _ = editing
    record = service.prepare(actor, request)

    def forbidden(*args, **kwargs):
        raise AssertionError("read cannot execute files")

    monkeypatch.setattr(SourceMutationDriver, "apply", forbidden)
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.record == record and not result.native_checkpoint_present
    assert not result.execution_authorized and not result.journal_checkpoint_acknowledged
    assert (target / "source.py").read_bytes() == b"value = 1\n"


@pytest.mark.parametrize("forged_checkpoint_id", [False, True])
def test_native_checkpoint_without_audit_acknowledgement_remains_unacknowledged(
    editing, monkeypatch, forged_checkpoint_id
):
    app, actor, _, service, request, _, _ = editing
    record = service.prepare(actor, request)
    event = service.event

    def crash_acknowledgement(session, row, actor, current, phase, approval_id):
        if phase == "checkpoint_acknowledged":
            raise RuntimeError("crash before durable acknowledgement")
        return event(session, row, actor, current, phase, approval_id)

    monkeypatch.setattr(service, "event", crash_acknowledgement)
    with pytest.raises(RuntimeError, match="durable acknowledgement"):
        service.acknowledge(actor, request, record)
    checkpoint, identifier, _, _ = service.checkpoint(actor, record)
    assert checkpoint is not None
    if forged_checkpoint_id:
        with service.repository.leases._write() as session:
            stored = session.get(SourceMutationRow, request.editing_record_id)
            stored.payload = stored.payload | {"checkpoint_id": identifier}
            assert stored.integrity_digest == intent_digest(
                record.model_copy(update={"checkpoint_id": identifier})
            )
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.native_checkpoint_present
    assert not result.journal_checkpoint_acknowledged


def test_acknowledged_history_refuses_cleared_checkpoint_claim(editing):
    app, actor, _, service, request, target, _ = editing
    record = service.prepare(actor, request)
    acknowledged = service.acknowledge(actor, request, record)
    before = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert before.record == acknowledged and before.journal_checkpoint_acknowledged
    with service.repository.leases._write() as session:
        stored = session.get(SourceMutationRow, request.editing_record_id)
        stored.payload = stored.payload | {"checkpoint_id": None}
        assert stored.integrity_digest == intent_digest(
            acknowledged.model_copy(update={"checkpoint_id": None})
        )
    with pytest.raises(DomainError) as error:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert error.value.code == "SOURCE_MUTATION_CHECKPOINT_INVALID"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def history_position(editing, monkeypatch, position):
    _, actor, _, service, request, _, _ = editing
    if position == "prepared":
        return service.prepare(actor, request)
    if position == "complete":
        return service.apply(actor, request)
    native = service.runtime.handle_authorized

    def interrupted(command, *args, **kwargs):
        if (
            command.state_reference.startswith("source-mutation:")
            and command.checkpoint_metadata.get("pendingIndex") == 0
            and bool(command.checkpoint_metadata.get("stagingInode")) == (position == "staged")
        ):
            raise RuntimeError("unacknowledged journal position")
        return native(command, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(service.runtime, "handle_authorized", interrupted)
        with pytest.raises(RuntimeError, match="unacknowledged journal position"):
            service.apply(actor, request)
    return service.current(actor, request)[0]


@pytest.mark.parametrize("position", ["prepared", "pending"])
@pytest.mark.parametrize(
    "field", ["operation_id", "original_approval_id", "created_at", "position"]
)
def test_history_unacknowledged_intent_requires_immutable_audit_provenance(
    editing, monkeypatch, position, field
):
    from app.models.source_mutation import ApproveSourceMutation

    app, actor, operator, service, request, target, _ = editing
    record = history_position(editing, monkeypatch, position)
    if field == "operation_id":
        changes = {field: "foreign-operation"}
    elif field == "original_approval_id":
        renewed = service.approve(
            operator,
            ApproveSourceMutation(
                editing_record_id=request.editing_record_id,
                expected_plan_hash=record.plan.plan_hash,
            ),
        )
        assert renewed.approval_id != record.original_approval_id
        changes = {field: renewed.approval_id}
    elif field == "created_at":
        changes = {field: record.created_at - timedelta(seconds=1)}
    elif position == "prepared":
        changes = {"state": "editing", "pending_index": 0}
    else:
        proposal = service.planning.read(actor, request.editing_record_id)
        changes = {
            "completed_count": 1,
            "pending_index": None,
            "prefix_digest": digest(
                [item.model_dump(mode="json") for item in proposal.plan.source_plan.preview]
            ),
        }
    altered = record.model_copy(update=changes)
    with service.repository.leases._write() as session:
        stored = session.get(SourceMutationRow, request.editing_record_id)
        stored.operation_id = altered.operation_id
        stored.payload = altered.model_dump(mode="json")
        stored.integrity_digest = intent_digest(altered)
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_HISTORY_INVALID"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_history_cannot_roll_back_to_an_earlier_audited_position(editing, monkeypatch):
    app, actor, _, service, request, _, _ = editing
    prepared = service.prepare(actor, request)
    pending = history_position(editing, monkeypatch, "pending")
    assert pending.pending_index == 0
    with service.repository.leases._write() as session:
        stored = session.get(SourceMutationRow, request.editing_record_id)
        stored.payload = prepared.model_dump(mode="json")
        stored.integrity_digest = intent_digest(prepared)
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_HISTORY_INVALID"


@pytest.mark.parametrize("position", ["prepared", "pending", "staged", "complete"])
def test_history_accepts_actual_prepared_and_phase_audit_positions(editing, monkeypatch, position):
    app, actor, _, _, request, _, _ = editing
    record = history_position(editing, monkeypatch, position)
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.record == record
    assert not result.execution_authorized and not result.current_source_measured
    assert result.journal_checkpoint_acknowledged == (position == "complete")


@pytest.mark.parametrize("phase", ["phase_recorded", "checkpoint_acknowledged"])
def test_history_advance_checkpoint_without_journal_commit_preserves_pending_position(
    editing, monkeypatch, phase
):
    app, actor, _, service, request, target, _ = editing
    native = service.event

    def interrupted(session, row, principal, record, event_phase, approval_id):
        if record.state == "editing" and record.completed_count == 1 and event_phase == phase:
            raise RuntimeError("advance checkpoint before journal commit")
        return native(session, row, principal, record, event_phase, approval_id)

    monkeypatch.setattr(service, "event", interrupted)
    with pytest.raises(RuntimeError, match="before journal commit"):
        service.apply(actor, request)
    pending = service.current(actor, request)[0]
    assert (
        pending.state == "editing" and pending.pending_index == 0 and pending.completed_count == 0
    )
    assert any(
        item.metadata.get("completedCount") == 1
        for item in service.runtime.checkpoints_authorized(pending.plan.runtime_run_id, actor)
        if item.state_reference == "source-mutation:" + pending.operation_id
    )
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.record == pending and result.record.state != "complete"
    assert not result.execution_authorized and not result.current_source_measured
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("lookup", ["creation", "mutation"])
@pytest.mark.parametrize("damage", ["json", "contract"])
def test_malformed_native_checkpoint_history_has_fixed_refusal(
    editing, monkeypatch, lookup, damage
):
    from app.db.models import AgentRuntimeCheckpointRow

    app, actor, _, service, request, target, _ = editing
    record = service.acknowledge(actor, request, service.prepare(actor, request))
    reader = history.MutationHistoryReader(app)

    def corrupt():
        with service.repository.leases._write() as session:
            if lookup == "mutation":
                checkpoint = session.get(
                    AgentRuntimeCheckpointRow, (record.checkpoint_id, record.plan.runtime_run_id)
                )
            else:
                checkpoint = session.scalar(
                    select(AgentRuntimeCheckpointRow)
                    .where(AgentRuntimeCheckpointRow.run_id == record.plan.runtime_run_id)
                    .order_by(AgentRuntimeCheckpointRow.checkpoint_sequence)
                )
            assert checkpoint is not None
            checkpoint.contract_json = (
                '{"private-fixture":'
                if damage == "json"
                else json.dumps({"private-fixture": "invalid-contract"})
            )

    if lookup == "creation":
        corrupt()
    else:
        native = reader.service.creation.checkpoint

        def creation_checkpoint(*args, **kwargs):
            result = native(*args, **kwargs)
            corrupt()
            return result

        monkeypatch.setattr(reader.service.creation, "checkpoint", creation_checkpoint)
    with pytest.raises(DomainError) as failure:
        reader.read(actor, request.editing_record_id)
    assert failure.value.code == (
        "SOURCE_MUTATION_CREATION_CHECKPOINT_INVALID"
        if lookup == "creation"
        else "SOURCE_MUTATION_CHECKPOINT_INVALID"
    )
    assert "private-fixture" not in str(failure.value) and failure.value.__suppress_context__
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_rehashed_foreign_attempt_cannot_replace_historical_provenance(editing):
    app, actor, _, service, request, _, _ = editing
    record = service.prepare(actor, request)
    payload = record.plan.model_dump(mode="json", exclude={"plan_hash"}) | {
        "attempt_id": "foreign-attempt"
    }
    altered_plan = record.plan.model_copy(update=payload | {"plan_hash": digest(payload)})
    altered = record.model_copy(update={"plan": altered_plan})
    with service.repository.leases._write() as session:
        stored = session.get(SourceMutationRow, request.editing_record_id)
        stored.payload = altered.model_dump(mode="json")
        stored.integrity_digest = intent_digest(altered)
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_HISTORY_INVALID"


@pytest.mark.parametrize("field", ["operationId", "editingRecordId", "planHash", "intentDigest"])
def test_history_acknowledgement_requires_exact_durable_audit_lineage(editing, field):
    app, actor, _, service, request, _, _ = editing
    record = service.acknowledge(actor, request, service.prepare(actor, request))
    with service.repository.leases._write() as session:
        event = session.scalar(
            select(AuditEventRow).where(
                AuditEventRow.event_type == "self_build.source_mutation.checkpoint_acknowledged"
            )
        )
        event.payload = event.payload | {"payload": event.payload["payload"] | {field: "foreign"}}
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.record == record and result.native_checkpoint_present
    assert not result.journal_checkpoint_acknowledged


def test_valid_mutation_checkpoint_cannot_hide_missing_creation_checkpoint(editing, monkeypatch):
    app, actor, _, service, request, _, _ = editing
    service.apply(actor, request)
    native = service.runtime.checkpoints_authorized

    def missing_creation(*args):
        return tuple(
            item
            for item in native(*args)
            if not item.state_reference.startswith("workspace-creation:")
        )

    monkeypatch.setattr(service.runtime, "checkpoints_authorized", missing_creation)
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_CREATION_CHECKPOINT_INVALID"


def test_historical_receipt_does_not_claim_current_bytes_after_source_drift(editing):
    app, actor, _, service, request, target, _ = editing
    recorded = service.apply(actor, request)
    (target / "source.py").write_bytes(b"later operator edit\n")
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.record == recorded and result.journal_checkpoint_acknowledged
    assert not result.current_source_measured and not result.execution_authorized
    assert (target / "source.py").read_bytes() == b"later operator edit\n"


def test_task_read_alone_does_not_reveal_protected_mutation_history(editing, monkeypatch):
    from types import SimpleNamespace

    app, actor, _, service, request, _, _ = editing
    service.prepare(actor, request)
    native = service.workspace.identity.check_permission_resource_access

    def denied(actor_id, permission_key, *args, **kwargs):
        if permission_key == "self_build.workspace":
            return SimpleNamespace(allowed=False)
        return native(actor_id, permission_key, *args, **kwargs)

    monkeypatch.setattr(service.workspace.identity, "check_permission_resource_access", denied)
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_EDIT_PERMISSION_DENIED"


def test_historical_self_approval_tampering_is_not_valid_provenance(editing):
    from app.db.models import AuditEventRow

    app, actor, _, service, request, _, _ = editing
    record = service.prepare(actor, request)
    with service.repository.leases._write() as session:
        session.get(AuditEventRow, record.original_approval_id).actor = actor.actor_id
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_HISTORY_INVALID"


def test_corrupt_mutation_checkpoint_cannot_be_presented_as_acknowledged_history(
    editing, monkeypatch
):
    app, actor, _, service, request, _, _ = editing
    record = service.prepare(actor, request)
    service.acknowledge(actor, request, record)
    checkpoints = service.runtime.checkpoints_authorized(record.plan.runtime_run_id, actor)
    native = service.runtime.checkpoints_authorized

    def altered(*args):
        return tuple(
            item.model_copy(update={"integrity_digest": "sha256:" + "0" * 64})
            if item.state_reference.startswith("source-mutation:")
            else item
            for item in native(*args)
        )

    assert any(item.state_reference.startswith("source-mutation:") for item in checkpoints)
    monkeypatch.setattr(service.runtime, "checkpoints_authorized", altered)
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_CHECKPOINT_INVALID"


@pytest.mark.parametrize("expiry", ["invalid", "2026-10-12T00:00:00"])
def test_history_refuses_invalid_original_approval_expiry(editing, expiry):
    from app.db.models import AuditEventRow

    app, actor, _, service, request, _, _ = editing
    record = service.prepare(actor, request)
    with service.repository.leases._write() as session:
        event = session.get(AuditEventRow, record.original_approval_id)
        event.payload = event.payload | {
            "payload": event.payload["payload"] | {"expiresAt": expiry}
        }
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_HISTORY_INVALID"


def test_history_accepts_expired_original_provenance_without_execution_authority(editing):
    from pydantic import ValidationError

    from app.db.models import AuditEventRow
    from app.models.source_mutation_history import MutationHistory

    app, actor, _, service, request, target, _ = editing
    record = service.prepare(actor, request)
    with service.repository.leases._write() as session:
        event = session.get(AuditEventRow, record.original_approval_id)
        event.payload = event.payload | {
            "payload": event.payload["payload"] | {"expiresAt": "2000-01-01T00:00:00+00:00"}
        }
    result = history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert result.record == record and not result.execution_authorized
    for flag in ("execution_authorized", "current_source_measured"):
        with pytest.raises(ValidationError):
            MutationHistory.model_validate(result.model_dump() | {flag: True})
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_history_requires_a_persisted_mutation_intent(editing):
    app, actor, _, _, request, target, _ = editing
    with pytest.raises(DomainError) as failure:
        history.MutationHistoryReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_MUTATION_INTENT_REQUIRED"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_history_storage_failure_never_exposes_database_details():
    from types import SimpleNamespace

    from sqlalchemy.exc import SQLAlchemyError

    def failed(*args):
        raise SQLAlchemyError("private source text and lease token")

    reader = history.MutationHistoryReader.__new__(history.MutationHistoryReader)
    reader.service = SimpleNamespace(planning=SimpleNamespace(read=failed))
    with pytest.raises(DomainError) as failure:
        reader.read(None, "0" * 64)
    assert failure.value.code == "SOURCE_MUTATION_STORAGE_FAILED"
    assert "private" not in str(failure.value)
    assert failure.value.__suppress_context__


def test_native_source_inspection_measures_completed_state_without_effects(editing, monkeypatch):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    inspector = MutationInspector(app)
    before = {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file()
    }

    def forbidden(*args, **kwargs):
        raise AssertionError("inspection cannot apply source effects or checkpoints")

    for name in ("apply", "prepare", "transition", "acknowledge"):
        monkeypatch.setattr(inspector.service, name, forbidden)
    result = inspector.inspect(actor, request)
    repeated = inspector.inspect(actor, request)
    assert result.operation_id == completed.operation_id
    assert result.checkpoint_id == completed.checkpoint_id
    assert result.matches_completed_mutation and result.current_source_measured
    assert not result.execution_authorized
    assert result.inspection_fingerprint == repeated.inspection_fingerprint
    assert "value =" not in result.model_dump_json()
    assert request.lease_token not in result.model_dump_json()
    assert before == {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize("drift", ["selected", "unrelated"])
def test_native_source_inspection_reports_current_drift_without_repair(editing, drift):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    path = target / ("source.py" if drift == "selected" else "later.py")
    path.write_bytes(b"later operator edit\n")
    result = MutationInspector(app).inspect(actor, request)
    assert not result.matches_completed_mutation
    assert result.current_source_measured and not result.execution_authorized
    assert path.read_bytes() == b"later operator edit\n"
    assert "later operator edit" not in result.model_dump_json()


@pytest.mark.parametrize("loss", ["approval", "lease", "hash", "stop"])
def test_native_source_inspection_requires_original_live_exact_authority(editing, loss):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    if loss == "stop":
        with service.repository.leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    else:
        changes = {
            "approval": {"approval_id": "foreign"},
            "lease": {"lease_token": "foreign"},
            "hash": {"expected_plan_hash": "0" * 64},
        }
        request = request.model_copy(update=changes[loss])
    with pytest.raises(DomainError):
        MutationInspector(app).inspect(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 2\n"


def test_native_source_inspection_requires_durable_completion_acknowledgement(editing):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    before = (target / "source.py").read_bytes()
    with service.repository.leases._write() as session:
        event = session.scalar(
            select(AuditEventRow)
            .where(AuditEventRow.event_type == "self_build.source_mutation.checkpoint_acknowledged")
            .order_by(AuditEventRow.sequence_number.desc())
        )
        event.payload = event.payload | {
            "payload": event.payload["payload"] | {"intentDigest": "foreign"}
        }
    with pytest.raises(DomainError) as failure:
        MutationInspector(app).inspect(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_CHECKPOINT_INVALID"
    assert (target / "source.py").read_bytes() == before


def test_native_source_inspection_refuses_incomplete_journal_without_effects(editing):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.prepare(actor, request)
    with pytest.raises(DomainError) as failure:
        MutationInspector(app).inspect(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_INSPECTION_INCOMPLETE"
    assert (target / "source.py").read_bytes() == b"value = 1\n"


@pytest.mark.parametrize("artifact", ["original", "stage", "owner", "claim", "marker"])
def test_native_source_inspection_refuses_tampered_artifacts_and_preserves_them(editing, artifact):
    from app.source_mutation.driver import staging_names
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    private = target.parent / (".jarvis-owner-" + target.name)
    before, after = staging_names(completed.operation_id, 0)
    paths = {
        "original": target / before,
        "stage": target / after,
        "owner": private / "owner.json",
        "claim": private / "target.json",
        "marker": target / ".jarvis-workspace.json",
    }
    path = paths[artifact]
    path.write_bytes(b"foreign artifact")
    with pytest.raises(DomainError):
        MutationInspector(app).inspect(actor, request)
    assert path.read_bytes() == b"foreign artifact"
    assert (target / "source.py").read_bytes() == b"value = 2\n"


def test_native_source_inspection_never_recreates_a_missing_owned_namespace(editing):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    private = target.parent / (".jarvis-owner-" + target.name)
    (private / "owner.json").unlink()
    with pytest.raises(DomainError):
        MutationInspector(app).inspect(actor, request)
    assert not (private / "owner.json").exists()
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("identity", ["hash", "path"])
def test_native_source_inspection_rejects_substituted_actual_observer(
    editing, monkeypatch, identity
):
    from app.source_mutation import inspection

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    native = inspection.CheckoutDriver

    def substituted(observer, authority_check):
        if identity == "hash":
            observer.executable_hash = "0" * 64
        else:
            observer.executable = Path(str(observer.executable).swapcase())
        result = native(observer, authority_check)

        def forbidden(*args, **kwargs):
            raise AssertionError("substituted native tool cannot run")

        result.invoke = forbidden
        return result

    monkeypatch.setattr(inspection, "CheckoutDriver", substituted)
    with pytest.raises(DomainError) as failure:
        inspection.MutationInspector(app).inspect(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_TOOL_CHANGED"
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("topology", ["hardlink", "case_alias"])
def test_native_source_inspection_refuses_unsafe_source_topology(editing, topology):
    import os

    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    if topology == "hardlink":
        os.link(target / "source.py", target / "alias.py")
    else:
        (target / "source.py").rename(target / "SOURCE.py")
    with pytest.raises(DomainError):
        MutationInspector(app).inspect(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 2\n"


def test_native_source_inspection_source_and_metadata_remain_read_pinned(editing, monkeypatch):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    inspector = MutationInspector(app)
    native = inspector._read
    blocked = []

    def guarded(directory, name, limit):
        data = native(directory, name, limit)
        if name.endswith(".before"):
            private = target.parent / (".jarvis-owner-" + target.name)
            for path in (
                target / "source.py",
                target / ".git",
                target / ".jarvis-workspace.json",
                private / "owner.json",
                private / "target.json",
            ):
                with pytest.raises(PermissionError):
                    with path.open("r+b") as stream:
                        stream.write(b"foreign")
                blocked.append(path.name)
        return data

    monkeypatch.setattr(inspector, "_read", guarded)
    result = inspector.inspect(actor, request)
    assert result.matches_completed_mutation and len(blocked) == 5


def test_native_source_inspection_revocation_during_scan_never_returns_measurement(
    editing, monkeypatch
):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    inspector = MutationInspector(app)
    native = inspector._read

    def stopped(directory, name, limit):
        data = native(directory, name, limit)
        if name.endswith(".before"):
            with service.repository.leases._write() as session:
                session.get(SystemStateRow, 1).emergency_stop = True
        return data

    monkeypatch.setattr(inspector, "_read", stopped)
    with pytest.raises(DomainError):
        inspector.inspect(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("method", ["inspect", "verify_artifacts"])
@pytest.mark.parametrize("loss", ["stop", "permission", "lease"])
def test_native_inspection_final_history_authority_loss_never_returns_measurement(
    editing, monkeypatch, method, loss
):
    from datetime import UTC

    from app.db.models import TaskLeaseRow
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, scope = editing
    service.apply(actor, request)
    inspector = MutationInspector(app)
    read = inspector.history.read
    calls = 0

    def revoked(*args):
        nonlocal calls
        result = read(*args)
        calls += 1
        if calls == 2:
            if loss == "permission":
                app.state.identity_service.assign_permission(
                    actor.actor_id, AssignPermissionRequest(effect="deny", **scope)
                )
            else:
                with service.repository.leases._write() as session:
                    if loss == "stop":
                        session.get(SystemStateRow, 1).emergency_stop = True
                    else:
                        session.get(TaskLeaseRow, result.record.plan.task_id).expires_at = (
                            datetime.now(UTC) - timedelta(seconds=1)
                        )
        return result

    monkeypatch.setattr(inspector.history, "read", revoked)
    with pytest.raises(DomainError):
        getattr(inspector, method)(actor, request)
    assert calls == 2
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("method", ["inspect", "verify_artifacts"])
@pytest.mark.parametrize("pin_boundary", ["pin_read_tree", "pin_source_tree"])
@pytest.mark.parametrize("stop", [True, False])
def test_native_inspection_final_pin_checks_retain_pins_and_recheck_authority(
    editing, monkeypatch, method, pin_boundary, stop
):
    from app.source_mutation import inspection

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    native = getattr(inspection, pin_boundary)
    checked = False

    def guarded(*args, **kwargs):
        check = native(*args, **kwargs)

        def final_check():
            nonlocal checked
            check()
            private = target.parent / (".jarvis-owner-" + target.name)
            for path in (
                target / "source.py",
                target / ".git",
                target / ".jarvis-workspace.json",
                private / "owner.json",
                private / "target.json",
            ):
                with pytest.raises(PermissionError):
                    with path.open("r+b") as stream:
                        stream.write(b"foreign")
            checked = True
            if stop:
                with service.repository.leases._write() as session:
                    session.get(SystemStateRow, 1).emergency_stop = True

        return final_check

    monkeypatch.setattr(inspection, pin_boundary, guarded)
    if stop:
        with pytest.raises(DomainError):
            getattr(inspection.MutationInspector(app), method)(actor, request)
    else:
        result = getattr(inspection.MutationInspector(app), method)(actor, request)
        source = result if method == "inspect" else result.source_inspection
        assert source.current_source_measured and source.matches_completed_mutation
    assert checked and (target / "source.py").read_bytes() == b"value = 2\n"


def test_native_source_inspection_rechecks_native_completion_checkpoint_before_return(
    editing, monkeypatch
):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    inspector = MutationInspector(app)
    read = inspector._read
    native = service.runtime.checkpoints_authorized

    def corrupted(*args):
        return tuple(
            item.model_copy(update={"integrity_digest": "sha256:" + "0" * 64})
            if item.state_reference.startswith("source-mutation:")
            else item
            for item in native(*args)
        )

    def guarded(directory, name, limit):
        data = read(directory, name, limit)
        if name.endswith(".before"):
            monkeypatch.setattr(service.runtime, "checkpoints_authorized", corrupted)
        return data

    monkeypatch.setattr(inspector, "_read", guarded)
    with pytest.raises(DomainError) as failure:
        inspector.inspect(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_CHECKPOINT_INVALID"
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("editing", ["add", "delete"], indirect=True)
def test_native_source_inspection_handles_add_and_delete_completed_state(editing):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    result = MutationInspector(app).inspect(actor, request)
    assert result.matches_completed_mutation and not result.execution_authorized
    assert result.operation_id == completed.operation_id
    assert len(result.code_state.changes) == 1
    delta = result.code_state.changes[0]
    if delta.path == "new.py":
        assert delta.before_hash is None and delta.after_hash
        assert (target / "new.py").read_bytes() == b"value = 2\n"
    else:
        assert delta.before_hash and delta.after_hash is None
        assert not (target / "source.py").exists()


def test_native_source_inspection_refuses_empty_foreign_artifact_directory(editing):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    foreign = target / ".jarvis-foreign"
    foreign.mkdir()
    with pytest.raises(DomainError) as failure:
        MutationInspector(app).inspect(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_FOREIGN_ARTIFACT"
    assert foreign.is_dir()


def test_native_source_inspection_rejects_case_colliding_sibling_directories(monkeypatch, tmp_path):
    from app.source_mutation import inspection

    monkeypatch.setattr(
        inspection.os, "walk", lambda *args, **kwargs: [(str(tmp_path), ["Alpha", "alpha"], [])]
    )
    with pytest.raises(DomainError) as failure:
        inspection.MutationInspector._check_namespace_names(tmp_path, set())
    assert failure.value.code == "SOURCE_MUTATION_INSPECTION_PATH_COLLISION"


def test_native_source_inspection_absence_probe_never_swallows_access_denial(monkeypatch, tmp_path):
    from contextlib import ExitStack, contextmanager

    from app.source_mutation import inspection

    @contextmanager
    def denied(path):
        raise PermissionError("denied")
        yield

    monkeypatch.setattr(inspection, "read_pin", denied)
    with ExitStack() as stack, pytest.raises(PermissionError):
        inspection.MutationInspector._require_absent(stack, tmp_path / "artifact")


def test_native_source_inspection_refuses_credential_names_before_content_reads(
    monkeypatch, tmp_path
):
    from app.source_mutation import inspection

    monkeypatch.setattr(
        inspection.os, "walk", lambda *args, **kwargs: [(str(tmp_path), [], [".env"])]
    )
    with pytest.raises(DomainError) as failure:
        inspection.MutationInspector._check_namespace_names(tmp_path, set())
    assert failure.value.code == "TOOL_PATH_DENIED"
    assert ".env" not in str(failure.value)


def test_expected_artifact_manifest_protected_read_survives_stop_without_native_claims(editing):
    from app.source_mutation.artifacts import ArtifactManifestReader
    from app.source_mutation.driver import staging_names

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    reader = ArtifactManifestReader(app)
    result = reader.read(actor, request.editing_record_id)
    before, after = staging_names(completed.operation_id, 0)
    assert [item.path for item in result.artifacts] == [before, after]
    assert result.original_approval_id == completed.original_approval_id
    assert result.checkpoint_id == completed.checkpoint_id
    from hashlib import sha256

    assert (
        result.artifacts[0].expected_identity.digest
        == sha256((target / before).read_bytes()).hexdigest()
    )
    assert not result.native_artifacts_verified and not result.deletion_authorized
    assert not result.execution_authorized and not result.checkout_root_lock_allowed
    with service.repository.leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    assert reader.read(actor, request.editing_record_id) == result
    assert (target / "source.py").read_bytes() == b"value = 2\n"


def test_expected_artifact_manifest_pending_intent_refuses_without_source_effects(editing):
    from app.source_mutation.artifacts import ArtifactManifestReader

    app, actor, _, service, request, target, _ = editing
    service.prepare(actor, request)
    with pytest.raises(DomainError) as failure:
        ArtifactManifestReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_ARTIFACTS_INCOMPLETE"
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    assert not list(target.glob(".jarvis-edit-*"))


def test_artifact_reader_refuses_native_only_completion_crash_gap(editing, monkeypatch):
    from app.source_mutation.artifacts import ArtifactManifestReader

    app, actor, _, service, request, _, _ = editing
    native = service.event

    def crash_final_ack(session, row, actor, record, phase, approval_id):
        if phase == "checkpoint_acknowledged" and record.state == "complete":
            raise RuntimeError("final acknowledgement crash")
        return native(session, row, actor, record, phase, approval_id)

    monkeypatch.setattr(service, "event", crash_final_ack)
    with pytest.raises(RuntimeError, match="final acknowledgement"):
        service.apply(actor, request)
    record = service.current(actor, request)[0]
    assert record.state == "finalizing"
    checkpoint, identifier, _, _ = service.checkpoint(actor, record)
    assert checkpoint is not None
    with service.repository.leases._write() as session:
        stored = session.get(SourceMutationRow, request.editing_record_id)
        stored.payload = stored.payload | {"state": "complete", "checkpoint_id": identifier}
    with pytest.raises(DomainError) as failure:
        ArtifactManifestReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_ARTIFACTS_POSITION_INVALID"


def test_expected_artifact_manifest_storage_error_does_not_expose_database_details():
    from types import SimpleNamespace

    from sqlalchemy.exc import SQLAlchemyError

    from app.source_mutation.artifacts import ArtifactManifestReader

    def failed(*args):
        raise SQLAlchemyError("private source text and lease token")

    reader = ArtifactManifestReader.__new__(ArtifactManifestReader)
    reader.history = SimpleNamespace(read=failed)
    with pytest.raises(DomainError) as failure:
        reader.read(None, "0" * 64)
    assert failure.value.code == "SOURCE_ARTIFACTS_STORAGE_FAILED"
    assert "private" not in str(failure.value) and failure.value.__suppress_context__


@pytest.mark.parametrize("editing", ["add", "modify", "delete"], indirect=True)
def test_native_artifact_verification_measures_exact_bounded_contract_without_effects(
    editing, monkeypatch
):
    from app.source_mutation.artifacts import ArtifactManifestReader
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    before = {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file()
    }
    inspector = MutationInspector(app)

    def forbidden(*args, **kwargs):
        raise AssertionError("artifact verification must not perform mutation")

    for name in ("apply", "prepare", "transition", "acknowledge"):
        monkeypatch.setattr(inspector.service, name, forbidden)
    result = inspector.verify_artifacts(actor, request)
    repeated = inspector.verify_artifacts(actor, request)
    assert result.manifest == ArtifactManifestReader(app).read(actor, request.editing_record_id)
    assert result.native_artifacts_verified and result.source_inspection.matches_completed_mutation
    assert not result.execution_authorized and not result.deletion_authorized
    assert not result.durable_artifact_ownership_verified
    assert result.verification_fingerprint == repeated.verification_fingerprint
    for actual in result.measurements:
        path = target / actual.path
        if actual.presence == "retained_original":
            info = path.stat()
            assert (actual.device, actual.inode, actual.byte_count) == (
                info.st_dev,
                info.st_ino,
                info.st_size,
            )
        else:
            assert not path.exists() and actual.inode is None and actual.digest is None
    assert request.lease_token not in result.model_dump_json()
    assert "value =" not in result.model_dump_json()
    assert before == {
        path.relative_to(target).as_posix(): path.read_bytes()
        for path in target.rglob("*")
        if path.is_file()
    }


@pytest.mark.parametrize(
    ("event_type", "error_code"),
    [
        (
            "self_build.workspace_creation.checkpoint_acknowledged",
            "SOURCE_MUTATION_CREATION_CHECKPOINT_INVALID",
        ),
        (
            "self_build.source_mutation.checkpoint_acknowledged",
            "SOURCE_MUTATION_CHECKPOINT_INVALID",
        ),
    ],
)
def test_native_artifact_verification_requires_persisted_acknowledgement_audit(
    editing, event_type, error_code
):
    from app.source_mutation.inspection import MutationInspector
    from app.source_mutation.repository import SourceMutationRow

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    inspector = MutationInspector(app)
    assert inspector.verify_artifacts(actor, request).native_artifacts_verified
    private = target.parent / (".jarvis-owner-" + target.name)

    def files():
        return {
            str(path): (path.read_bytes(), path.stat().st_ino)
            for directory in (target, private)
            for path in directory.rglob("*")
            if path.is_file()
        }

    before = files()
    # Simulate missing durable evidence in this isolated database, keeping the
    # native checkpoints and completed journal projection intact.
    with service.repository.leases._write() as session:
        event = session.scalar(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == event_type,
                AuditEventRow.task_id == completed.plan.task_id,
            )
            .order_by(AuditEventRow.sequence_number.desc())
        )
        assert event is not None
        removed_id = event.id
        session.delete(event)
    with service.repository.sessions() as session:
        assert session.get(AuditEventRow, removed_id) is None
    with pytest.raises(DomainError) as failure:
        MutationInspector(app).verify_artifacts(actor, request)
    assert failure.value.code == error_code
    assert files() == before
    with service.repository.sessions() as session:
        assert session.get(
            SourceMutationRow, request.editing_record_id
        ).payload == completed.model_dump(mode="json")


@pytest.mark.parametrize("loss", ["approval", "lease", "hash", "stop"])
def test_native_artifact_verification_requires_current_original_authority(editing, loss):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    if loss == "stop":
        with service.repository.leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    else:
        request = request.model_copy(
            update={
                "approval": {"approval_id": "foreign"},
                "lease": {"lease_token": "foreign"},
                "hash": {"expected_plan_hash": "0" * 64},
            }[loss]
        )
    with pytest.raises(DomainError):
        MutationInspector(app).verify_artifacts(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 2\n"


@pytest.mark.parametrize("artifact", ["backup", "stage", "root_lock", "hardlink"])
def test_native_artifact_verification_refuses_foreign_artifacts_without_cleanup(editing, artifact):
    import os

    from app.source_mutation.driver import staging_names
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    before, after = staging_names(completed.operation_id, 0)
    if artifact == "hardlink":
        path = target / "alias.py"
        os.link(target / before, path)
    else:
        path = (
            target
            / {"backup": before, "stage": after, "root_lock": ".jarvis-workspace.lock"}[artifact]
        )
        path.write_bytes(b"foreign")
    content = path.read_bytes()
    with pytest.raises(DomainError):
        MutationInspector(app).verify_artifacts(actor, request)
    assert path.read_bytes() == content
    assert (target / "source.py").read_bytes() == b"value = 2\n"


def test_native_inspection_accepts_read_tool_coordination_metadata_without_locking(editing):
    from app.models.tool_execution import ToolScope, ToolStep
    from app.source_mutation.inspection import MutationInspector
    from app.tool_execution.filesystem import WorkspaceToolRegistry

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    creation = service.current(actor, request)[2]
    configured = Path(service.workspace.policies.get("jarvis").worktree_root) / target.name
    registry = WorkspaceToolRegistry(json.dumps({creation.workspace_id: str(configured)}))
    scope = ToolScope(
        workspaceId=creation.workspace_id,
        allowedTools=list(creation.plan.allowed_tools),
        readPrefixes=list(creation.plan.read_prefixes),
    )
    registry.execute(ToolStep(tool="workspace.read", path="source.py"), scope)
    lock = target / ".jarvis-workspace.lock"
    identity = (lock.stat().st_dev, lock.stat().st_ino)
    result = MutationInspector(app).verify_artifacts(actor, request)
    assert result.native_artifacts_verified and result.source_inspection.matches_completed_mutation
    assert result.manifest.operation_id == completed.operation_id
    assert lock.read_bytes() == b"0" and (lock.stat().st_dev, lock.stat().st_ino) == identity


def test_native_artifact_verification_drift_does_not_claim_completed_source_freshness(editing):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    (target / "source.py").write_bytes(b"later change\n")
    result = MutationInspector(app).verify_artifacts(actor, request)
    assert (
        result.native_artifacts_verified and not result.source_inspection.matches_completed_mutation
    )
    assert not result.execution_authorized and not result.deletion_authorized
    assert "later change" not in result.model_dump_json()


def test_native_artifact_verification_rechecks_stop_after_backup_measurement(editing, monkeypatch):
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    service.apply(actor, request)
    inspector = MutationInspector(app)
    native = inspector._read

    def stopped(directory, name, limit):
        data = native(directory, name, limit)
        if name.endswith(".before"):
            with service.repository.leases._write() as session:
                session.get(SystemStateRow, 1).emergency_stop = True
        return data

    monkeypatch.setattr(inspector, "_read", stopped)
    with pytest.raises(DomainError):
        inspector.verify_artifacts(actor, request)
    assert (target / "source.py").read_bytes() == b"value = 2\n"


def test_native_artifact_verification_same_bytes_replacement_never_claims_durable_ownership(
    editing,
):
    from app.source_mutation.driver import staging_names
    from app.source_mutation.inspection import MutationInspector

    app, actor, _, service, request, target, _ = editing
    completed = service.apply(actor, request)
    inspector = MutationInspector(app)
    first = inspector.verify_artifacts(actor, request)
    before, _ = staging_names(completed.operation_id, 0)
    path = target / before
    data = path.read_bytes()
    # Retain the old inode in this isolated fixture to prevent filesystem reuse.
    saved = target.parent / ("saved-original-" + target.name)
    path.rename(saved)
    path.write_bytes(data)
    second = inspector.verify_artifacts(actor, request)
    assert second.measurements[0].inode != first.measurements[0].inode
    assert second.verification_fingerprint != first.verification_fingerprint
    assert second.native_artifacts_verified and second.source_inspection.matches_completed_mutation
    assert not second.durable_artifact_ownership_verified and not second.deletion_authorized
    assert path.read_bytes() == saved.read_bytes() == data


def test_native_artifact_verification_identity_stat_uses_extended_windows_path(
    editing, monkeypatch
):
    from app.source_mutation import inspection

    app, actor, _, service, request, _, _ = editing
    service.apply(actor, request)
    native = inspection.os.stat
    observed = []

    def guarded(path, *args, **kwargs):
        if str(path).endswith(".before"):
            assert str(path).startswith("\\\\?\\")
            observed.append(str(path))
        return native(path, *args, **kwargs)

    monkeypatch.setattr(inspection.os, "stat", guarded)
    assert (
        inspection.MutationInspector(app).verify_artifacts(actor, request).native_artifacts_verified
    )
    assert observed


@pytest.mark.parametrize("nested_reader", ["history", "planning"])
def test_artifact_reader_translates_real_nested_database_read_errors(
    editing, monkeypatch, nested_reader
):
    from sqlalchemy.exc import SQLAlchemyError
    from sqlalchemy.orm import Session

    from app.source_edit_planning.repository import SourceEditingPlanRow
    from app.source_mutation.artifacts import ArtifactManifestReader

    app, actor, _, service, request, _, _ = editing
    service.prepare(actor, request)
    entity = SourceMutationRow if nested_reader == "history" else SourceEditingPlanRow
    native = Session.get

    def storage_failure(session, model, *args, **kwargs):
        if model is entity:
            raise SQLAlchemyError("private source text and lease token")
        return native(session, model, *args, **kwargs)

    monkeypatch.setattr(Session, "get", storage_failure)
    with pytest.raises(DomainError) as failure:
        ArtifactManifestReader(app).read(actor, request.editing_record_id)
    assert failure.value.code == "SOURCE_ARTIFACTS_STORAGE_FAILED"
    assert "private" not in str(failure.value) and failure.value.__suppress_context__


def test_source_mutation_published_recovery_foreign_stage_never_records_completion(
    editing, monkeypatch
):
    from app.source_mutation import driver as mutation_driver

    _, actor, _, service, request, target, _ = editing
    native = mutation_driver.rename_pinned

    def interrupted(fd, leaf):
        native(fd, leaf)
        if leaf == "source.py":
            raise RuntimeError("interrupted published source")

    monkeypatch.setattr(mutation_driver, "rename_pinned", interrupted)
    with pytest.raises(RuntimeError, match="interrupted published source"):
        service.apply(actor, request)
    pending = service.current(actor, request)[0]
    assert pending.state == "editing" and pending.pending_index == 0
    _, after = mutation_driver.staging_names(pending.operation_id, 0)
    stage = target / after
    stage.write_bytes(b"foreign published recovery artifact")
    monkeypatch.setattr(mutation_driver, "rename_pinned", native)
    with pytest.raises(DomainError) as failure:
        service.apply(actor, request)
    assert failure.value.code == "SOURCE_MUTATION_FOREIGN_ARTIFACT"
    refused = service.current(actor, request)[0]
    assert refused == pending
    assert stage.read_bytes() == b"foreign published recovery artifact"
    assert (target / "source.py").read_bytes() == b"value = 2\n"
    assert not any(
        item.resume_cursor.startswith("complete")
        for item in service.runtime.checkpoints_authorized(refused.plan.runtime_run_id, actor)
        if item.state_reference.startswith("source-mutation:")
    )


@pytest.mark.parametrize(
    ("fixture", "code"),
    [
        ("git_workspace", "SELF_BUILD_GIT_PERMISSION_DENIED"),
        ("creation", "SELF_BUILD_CREATION_PERMISSION_DENIED"),
    ],
)
def test_executor_denial_during_sponsor_check_prevents_native_work(
    request, fixture, code, monkeypatch
):
    from datetime import UTC

    from app.identity import service as identity

    app, actor, _, service, target, body, *rest = request.getfixturevalue(fixture)
    workspace_id = target.workspace_id if fixture == "git_workspace" else target
    blocked = datetime.now(UTC) + timedelta(hours=1)
    app.state.identity_service.assign_permission(
        actor.actor_id, AssignPermissionRequest(effect="deny", starts_at=blocked, **rest[-1])
    )
    operator = service.operator
    checked = []

    def delayed(*args):
        result = operator(*args)
        checked.append(True)
        monkeypatch.setattr(identity, "now", lambda: blocked)
        return result

    monkeypatch.setattr(service, "operator", delayed)
    with service.repository.leases._write() as session:
        with pytest.raises(DomainError) as denied:
            service.fence(actor, workspace_id, body, session)
        assert checked and denied.value.code == code
        assert session.get(DevelopmentWorkspaceRow, workspace_id).creation_json is None


@pytest.mark.parametrize("fault", ["permission", "cancelled"])
def test_executor_edit_denied_during_last_sponsor_check_never_renames(editing, monkeypatch, fault):
    from contextlib import contextmanager
    from contextvars import ContextVar
    from datetime import UTC
    from threading import Event
    from types import SimpleNamespace

    from app.identity import service as identity
    from app.source_mutation import driver

    app, actor, _, service, request, target, scope = editing
    blocked = datetime.now(UTC) + timedelta(hours=1)
    app.state.identity_service.assign_permission(
        actor.actor_id, AssignPermissionRequest(effect="deny", starts_at=blocked, **scope)
    )
    stopped = Event()
    executor = SimpleNamespace(_native_stop=ContextVar("native_stop", default=stopped))
    monkeypatch.setattr(app.state, "development_executor", executor, raising=False)
    stage = driver.staging_file
    operator = service.operator
    staged = False
    checked = []

    @contextmanager
    def after_stage(*args, **kwargs):
        nonlocal staged
        with stage(*args, **kwargs) as opened:
            yield opened
        staged = True

    def slow_operator(*args):
        operator(*args)
        if staged:
            checked.append(True)
            if fault == "cancelled":
                stopped.set()
            else:
                monkeypatch.setattr(identity, "now", lambda: blocked)

    monkeypatch.setattr(driver, "staging_file", after_stage)
    monkeypatch.setattr(service, "operator", slow_operator)
    monkeypatch.setattr(
        driver, "rename_pinned", lambda *args: pytest.fail("rename after executor denial")
    )
    with pytest.raises(DomainError) as error:
        service.apply(actor, request)
    assert checked and error.value.code == (
        "SOURCE_MUTATION_PERMISSION_DENIED"
        if fault == "permission"
        else "DEVELOPMENT_AUTHORITY_LOST"
    )
    assert (target / "source.py").read_bytes() == b"value = 1\n"

"""Real native admission/dispatch recovery; deterministic responses are not coding proof."""

import json
from datetime import timedelta

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, OutboxEventRow, SystemStateRow, TaskRow
from app.development_agent.dispatch import DevelopmentDispatchService
from app.development_agent.repository import DevelopmentAdmissionRow, DevelopmentDispatchRow
from app.model_providers.contracts import ModelExecutionResponse
from app.models.development_dispatch import DevelopmentLimits
from app.models.identity import AssignPermissionRequest
from app.self_build.policy import digest
from tests.test_development_agent import proposal

pytest_plugins = ["tests.test_development_agent"]


def limits(**changes):
    return DevelopmentLimits(
        provider="openai-development",
        model="coding-model",
        completion_criteria=("The accessor returns the configured value.",),
        **changes,
    )


def admit(development, **changes):
    app, actor, operator, authority, _, _, _, context = development
    service = DevelopmentDispatchService(app)
    policy = limits(**changes)
    plan = service.preview(actor, context.workspace_id, authority, context.selection, policy)
    root = service.admit(
        operator, actor, context.workspace_id, authority, context.selection, policy, plan.plan_hash
    )
    return service, root


def _capacity_peer(app, seed, *, ordinal=1):
    """Coherent stored peers for native arbitration; no execution authority grant."""
    from copy import deepcopy

    from app.db.models import DevelopmentWorkspaceRow

    task_id, workspace_id = f"capacity-peer-{ordinal}", f"capacity-workspace-{ordinal}"
    with app.state.repository.session_factory.begin() as session:
        task = session.get(TaskRow, seed.plan.task_id)
        session.add(
            TaskRow(
                **{
                    **{c.name: deepcopy(getattr(task, c.name)) for c in TaskRow.__table__.columns},
                    "id": task_id,
                }
            )
        )
        session.flush()
        owner = session.get(DevelopmentWorkspaceRow, seed.plan.workspace_id)
        session.add(
            DevelopmentWorkspaceRow(
                **{
                    **{
                        c.name: deepcopy(getattr(owner, c.name))
                        for c in DevelopmentWorkspaceRow.__table__.columns
                    },
                    "id": workspace_id,
                    "task_id": task_id,
                    "repository_id": f"peer-repo-{ordinal}",
                    "repository_identity": f"peer-repository-{ordinal}",
                }
            )
        )
        session.flush()
        plan = seed.plan.model_copy(update={"task_id": task_id, "workspace_id": workspace_id})
        plan = plan.model_copy(
            update={"plan_hash": digest(plan.model_dump(mode="json", exclude={"plan_hash"}))}
        )
        payload = seed.model_copy(update={"plan": plan}).model_dump(mode="json")
        session.add(
            DevelopmentAdmissionRow(
                task_id=task_id, payload=payload, integrity_digest=digest(payload)
            )
        )
    return task_id


def test_separate_development_capacity_preserves_durable_owners_and_recovery(development):
    from app.db.models import DevelopmentWorkspaceRow
    from app.development_agent.coordination import require_independent_scope
    from app.models.development_agent import ContextSelection

    app, actor, operator, authority, _, _, _, context = development
    service, root = admit(development)
    app.state.settings.autonomous_worker_max_concurrency = 4
    app.state.settings.model_inference_max_concurrency = 4
    app.state.model_router.capacity.maximum = 4
    assert app.state.model_router.capacity.snapshot().maximumConcurrentRequests == 4

    def observed():
        from app.development_agent.coordination import development_capacity_status

        return development_capacity_status(app.state.repository.session_factory, 1)

    assert observed().admittedTasks == 1 and observed().status == "waiting"
    contender = root.plan.model_copy(
        update={
            "task_id": "new-independent-task",
            "selection": ContextSelection(paths=("independent.py",)),
        }
    )

    def check(plan, ceiling):
        with app.state.repository.session_factory() as session:
            return require_independent_scope(
                session,
                session.get(DevelopmentWorkspaceRow, context.workspace_id),
                plan,
                maximum_active_tasks=ceiling,
            )

    with pytest.raises(DomainError) as error:
        check(contender, 1)
    assert error.value.code == "DEVELOPMENT_TASK_CAPACITY_BUSY"
    check(contender, 2)
    peer_id = _capacity_peer(app, root)
    assert observed().admittedTasks == 2
    app.state.settings.development_max_active_tasks = 1
    assert (
        service.admit(
            operator,
            actor,
            context.workspace_id,
            authority,
            context.selection,
            root.plan.limits,
            root.plan.plan_hash,
        )
        == root
    )
    with pytest.raises(DomainError):
        check(contender, 2)
    assert observed().admittedTasks == 2
    check(contender, 3)
    app.state.repository.reload()
    with app.state.repository.session_factory.begin() as session:
        task = session.get(TaskRow, peer_id)
        task.status, task.retry_count, task.maximum_retries = "failed", 0, 2
    with pytest.raises(DomainError):
        check(contender, 2)
    with app.state.repository.session_factory.begin() as session:
        task = session.get(TaskRow, peer_id)
        task.retry_count = task.maximum_retries
    check(contender, 2)
    assert observed().admittedTasks == 1
    with app.state.repository.session_factory.begin() as session:
        session.get(TaskRow, root.plan.task_id).status = "completed"
    check(contender, 1)
    assert observed().admittedTasks == 0 and observed().status == "available"


def test_development_capacity_rechecks_stale_preview_under_native_write_fence(
    development, monkeypatch
):
    from datetime import UTC, datetime

    from app.development_agent import dispatch
    from app.models.development_dispatch import DevelopmentAdmission

    app, actor, operator, authority, _, _, _, context = development
    service, policy = DevelopmentDispatchService(app), limits()
    plan = service.preview(actor, context.workspace_id, authority, context.selection, policy)
    _capacity_peer(
        app,
        DevelopmentAdmission(
            plan=plan,
            approval_id="fixture-peer",
            approved_by=operator.actor_id,
            admitted_at=datetime.now(UTC),
        ),
    )
    entered, original = [], dispatch.require_independent_scope

    def guarded(session, *args, **kwargs):
        entered.append(session.connection().connection.driver_connection.in_transaction)
        return original(session, *args, **kwargs)

    monkeypatch.setattr(dispatch, "require_independent_scope", guarded)
    with pytest.raises(DomainError) as error:
        service.admit(
            operator,
            actor,
            context.workspace_id,
            authority,
            context.selection,
            policy,
            plan.plan_hash,
        )
    assert error.value.code == "DEVELOPMENT_TASK_CAPACITY_BUSY"
    assert entered == [True]
    with app.state.repository.session_factory() as session:
        assert session.get(DevelopmentAdmissionRow, plan.task_id) is None
    app.state.settings.development_max_active_tasks = 2
    admitted = service.admit(
        operator, actor, context.workspace_id, authority, context.selection, policy, plan.plan_hash
    )
    assert admitted.plan == plan
    assert entered == [True, True]


def test_development_task_capacity_configuration_is_separate_and_bounded(monkeypatch):
    from app.core.config import Settings

    monkeypatch.delenv("JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS", raising=False)
    assert Settings(_env_file=None).development_max_active_tasks == 1
    for valid in (1, 4):
        monkeypatch.setenv("JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS", str(valid))
        assert Settings(_env_file=None).development_max_active_tasks == valid
        assert (
            Settings(
                _env_file=None, JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS=valid
            ).development_max_active_tasks
            == valid
        )
    for invalid in (0, 5, True, 1.5):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS=invalid)
        from app.development_agent.coordination import require_independent_scope

        with pytest.raises(DomainError) as error:
            require_independent_scope(None, None, None, maximum_active_tasks=invalid)
        assert error.value.code == "DEVELOPMENT_TASK_CAPACITY_INVALID"


def test_native_scope_arbitration_survives_restart_and_preserves_retryable_owner(development):
    from app.db.models import DevelopmentWorkspaceRow
    from app.development_agent.coordination import require_independent_scope
    from app.models.development_agent import ContextSelection

    app, _, _, _, _, _, _, context = development
    _, root = admit(development)
    contender = root.plan.model_copy(update={"task_id": "task-independent"})
    with app.state.repository.session_factory() as session:
        workspace = session.get(DevelopmentWorkspaceRow, context.workspace_id)
        with pytest.raises(DomainError) as error:
            require_independent_scope(session, workspace, contender)
        assert error.value.code == "DEVELOPMENT_SOURCE_SCOPE_BUSY"
        require_independent_scope(
            session,
            workspace,
            contender.model_copy(update={"selection": ContextSelection(paths=("independent.py",))}),
            maximum_active_tasks=2,
        )
        # The current task retains its own scope across replay/correction.
        require_independent_scope(session, workspace, root.plan)
    app.state.repository.reload()
    with app.state.repository.session_factory.begin() as session:
        task = session.get(TaskRow, root.plan.task_id)
        task.status = "failed"
        task.retry_count = 0
        task.maximum_retries = 2
    with app.state.repository.session_factory() as session:
        workspace = session.get(DevelopmentWorkspaceRow, context.workspace_id)
        with pytest.raises(DomainError):
            require_independent_scope(session, workspace, contender)
    with app.state.repository.session_factory.begin() as session:
        task = session.get(TaskRow, root.plan.task_id)
        task.retry_count = task.maximum_retries
    with app.state.repository.session_factory() as session:
        require_independent_scope(
            session, session.get(DevelopmentWorkspaceRow, context.workspace_id), contender
        )


@pytest.mark.parametrize("workspace", ["improvement"], indirect=True)
def test_native_subsystem_scope_blocks_disjoint_files_of_another_improvement(development):
    from app.db.models import DevelopmentWorkspaceRow
    from app.development_agent.coordination import require_independent_scope
    from app.models.development_agent import ContextSelection

    app, _, _, _, _, _, _, context = development
    _, root = admit(development)
    contender = root.plan.model_copy(
        update={
            "task_id": "task-independent",
            "selection": ContextSelection(paths=("independent.py",)),
        }
    )
    with app.state.repository.session_factory() as session, pytest.raises(DomainError) as error:
        require_independent_scope(
            session,
            session.get(DevelopmentWorkspaceRow, context.workspace_id),
            contender,
            maximum_active_tasks=4,
        )
    assert error.value.code == "DEVELOPMENT_SUBSYSTEM_BUSY"


def test_corrupt_active_scope_cannot_disappear_through_workspace_lookup(development):
    from app.db.models import DevelopmentWorkspaceRow
    from app.development_agent.coordination import require_independent_scope

    app, _, _, _, _, _, _, context = development
    _, root = admit(development)
    contender = root.plan.model_copy(update={"task_id": "task-independent"})
    with app.state.repository.session_factory.begin() as session:
        stored = session.get(DevelopmentAdmissionRow, root.plan.task_id)
        payload = json.loads(json.dumps(stored.payload))
        payload["plan"]["workspace_id"] = "missing-workspace"
        stored.payload = payload
    with app.state.repository.session_factory() as session, pytest.raises(DomainError) as error:
        require_independent_scope(
            session, session.get(DevelopmentWorkspaceRow, context.workspace_id), contender
        )
    assert error.value.code == "DEVELOPMENT_COORDINATION_INVALID"
    from app.development_agent.coordination import development_capacity_status

    observed = development_capacity_status(app.state.repository.session_factory, 4)
    assert observed.status == "unavailable" and observed.admittedTasks is None
    assert observed.observedAt is None


@pytest.mark.parametrize(
    "left,right,conflict",
    [
        ("Source.py", "source.py", True),
        ("src/module", "src/module/new.py", True),
        ("src/module.py", "src/module_helpers.py", False),
        ("api/source.py", "web/source.py", False),
    ],
)
def test_development_source_scope_compares_native_path_components(left, right, conflict):
    from app.development_agent.coordination import overlapping_paths

    assert overlapping_paths(left, right) is conflict


def test_request_dependency_upgrade_invalidates_persisted_admission(development, monkeypatch):
    from pathlib import Path

    from app.development_agent import dispatch

    _, actor, _, authority, _, _, _, context = development
    service, admitted = admit(development)
    original_digest = dispatch.POLICY_DIGEST
    original_read = Path.read_text
    source_root = Path(dispatch.__file__).resolve().parents[1]
    for name in (
        "development_agent/request.py",
        "development_agent/context.py",
        "development_agent/provider.py",
        "development_agent/execution.py",
        "development_agent/config.py",
        "development_agent/hosted.py",
        "development_agent/review.py",
        "development_agent/baselines.py",
        "development_agent/baseline_repository.py",
        "models/development_baseline.py",
        "models/source_mutation_inspection.py",
        "models/source_artifact_verification.py",
        "models/source_artifacts.py",
        "models/git_changes.py",
        "self_build/native_artifacts.py",
        "self_build/checkout_driver.py",
        "self_build/commit_metadata.py",
        "source_mutation/inspection.py",
        "source_mutation/history.py",
        "source_mutation/artifacts.py",
        "source_mutation/driver.py",
        "source_mutation/native.py",
        "models/development_review.py",
        "development_agent/lineages.py",
        "development_agent/corrections.py",
        "models/development_lineage.py",
        "development_agent/publication.py",
        "models/development_publication.py",
        "models/development_agent.py",
        "models/context.py",
        "models/domain.py",
        "context/assembler.py",
        "context/security.py",
        "context/budget.py",
        "model_providers/tool_calls.py",
        "model_providers/policy.py",
        "model_providers/ollama.py",
        "model_providers/openai_compatible.py",
        "model_providers/factory.py",
        "provider_configuration/bootstrap.py",
        "provider_configuration/runtime.py",
        "provider_configuration/repository.py",
        "provider_configuration/protection.py",
        "provider_configuration/service.py",
        "provider_configuration/router.py",
        "provider_configuration/provisioning.py",
        "provider_configuration/metadata.py",
        "models/provider_configuration.py",
        "model_providers/free_capacity.py",
        "model_providers/free_endpoints.py",
        "model_providers/security.py",
        "models/ai_capacity.py",
        "core/config.py",
        "model_providers/router.py",
        "model_providers/registry.py",
        "model_providers/retry.py",
        "model_providers/http.py",
        "model_providers/budget.py",
        "source_edit_planning/service.py",
        "source_edit_planning/projection.py",
        "source_mutation/service.py",
    ):
        changed_path = source_root / name

        def upgraded(path, *args, _changed=changed_path, **kwargs):
            text = original_read(path, *args, **kwargs)
            return text + "\n# simulated deployment change\n" if path == _changed else text

        monkeypatch.setattr(Path, "read_text", upgraded)
        changed_digest = dispatch.policy_digest()
        assert changed_digest != original_digest, name
        monkeypatch.setattr(dispatch, "POLICY_DIGEST", changed_digest)
        with service.repository.sessions() as session:
            row = service.repository.lookup(session, context.workspace_id)
            with pytest.raises(DomainError) as error:
                service.root(session, actor, row, authority)
        assert error.value.code == "DEVELOPMENT_ADMISSION_CONFLICT"
    from app.development_agent.lineages import DevelopmentLineageService

    monkeypatch.setattr(dispatch, "POLICY_DIGEST", changed_digest)
    with service.repository.sessions() as session:
        with pytest.raises(DomainError) as lineage_error:
            DevelopmentLineageService(development[0]).origin(session, actor, context.task_id)
        assert lineage_error.value.code == "DEVELOPMENT_ADMISSION_CONFLICT"
        assert session.get(DevelopmentAdmissionRow, context.task_id) is not None
    monkeypatch.setattr(dispatch, "POLICY_DIGEST", original_digest)
    with service.repository.sessions() as session:
        row = service.repository.lookup(session, context.workspace_id)
        assert service.root(session, actor, row, authority)[0] == admitted


def test_live_assembler_limits_are_frozen_in_admission(development, monkeypatch):
    from app.models.development_dispatch import AdmissionPlan

    app, actor, _, authority, _, _, _, context = development
    service, admitted = admit(development)
    assembler = app.state.context_assembler
    assert AdmissionPlan.model_json_schema()["properties"]["assembly_limits"]
    assert admitted.plan.assembly_limits.maximum_tokens == assembler.maximum_tokens
    assert (
        admitted.plan.assembly_limits.maximum_total_characters == assembler.maximum_total_characters
    )
    for name in type(admitted.plan.assembly_limits).model_fields:
        original = getattr(assembler, name)
        changed = not original if type(original) is bool else original + 1
        monkeypatch.setattr(assembler, name, changed)
        # A new service models restart against the same persisted root with new settings.
        restarted_service = DevelopmentDispatchService(app)
        with restarted_service.repository.sessions() as session:
            row = restarted_service.repository.lookup(session, context.workspace_id)
            with pytest.raises(DomainError) as error:
                restarted_service.root(session, actor, row, authority)
        assert error.value.code == "DEVELOPMENT_ADMISSION_CONFLICT", name
        monkeypatch.setattr(assembler, name, original)
    with service.repository.sessions() as session:
        row = service.repository.lookup(session, context.workspace_id)
        assert service.root(session, actor, row, authority)[0] == admitted


def test_assembler_change_during_request_rolls_back_dispatch(development, monkeypatch):
    app, actor, _, authority, _, _, _, context = development
    service, _ = admit(development)
    assembler = app.state.context_assembler
    assemble = assembler.assemble

    def replace_limits(*args, **kwargs):
        result = assemble(*args, **kwargs)
        assembler.maximum_total_characters += 1
        return result

    monkeypatch.setattr(assembler, "assemble", replace_limits)
    with pytest.raises(DomainError) as error:
        service.reserve(actor, context.workspace_id, authority, context.selection, "changed-policy")
    assert error.value.code == "DEVELOPMENT_ADMISSION_CONFLICT"
    with service.repository.sessions() as session:
        assert list(session.scalars(select(DevelopmentDispatchRow))) == []
        assert (
            list(
                session.scalars(
                    select(AuditEventRow).where(
                        AuditEventRow.event_type == "development.dispatch.reserved"
                    )
                )
            )
            == []
        )
        assert (
            list(
                session.scalars(
                    select(OutboxEventRow).where(
                        OutboxEventRow.event_type == "development.dispatch.reserved"
                    )
                )
            )
            == []
        )


def result(record, **changes):
    data = dict(
        content=proposal(record.reservation.context).model_dump_json(),
        provider="openai-development",
        model="coding-model",
        input_tokens=80,
        output_tokens=90,
        total_tokens=170,
        usage_quality="exact",
        latency_ms=5,
        finish_reason="stop",
        task_id=record.reservation.context.task_id,
        correlation_id=record.reservation.dispatch_id,
        request_id="resp_native-test",
    )
    data.update(changes)
    return ModelExecutionResponse(**data)


@pytest.mark.parametrize(
    "changes",
    [
        {"maximum_dispatches": True},
        {"maximum_dispatches": 9},
        {"output_tokens_per_dispatch": 16385},
        {"maximum_seconds": 3601},
        {"maximum_reserved_output_tokens": 4000},
        {"completion_criteria": ()},
    ],
)
def test_limits_are_strict_and_bounded(changes):
    data = limits().model_dump()
    data.update(changes)
    with pytest.raises(ValidationError):
        DevelopmentLimits(**data)


def test_native_dispatch_response_restart_and_one_root_budget(development):
    app, actor, operator, authority, _, target, _, context = development
    service, root = admit(development)
    args = (actor, context.workspace_id, authority, context.selection)
    record, fresh = service.reserve(*args, "iteration-1")
    assert fresh and record.reservation.ordinal == 1
    replay, fresh = service.reserve(*args, "iteration-1")
    assert not fresh and replay == record
    assert "value = 1" not in repr(record)
    assert record.reservation.request.metadata["context_hash"] == context.context_hash
    assert record.reservation.request.output_schema.name == "development_proposal_v1"
    assert not record.reservation.request.tools
    assert record.reservation.context_manifest["includedSources"]
    response = result(record)
    for invalid in ('{"summary":"private-reply"}', '{"files":[],"files":[]}', "[]", "[" * 2000):
        with pytest.raises(DomainError) as failure:
            service.validate_response(record, root, result(record, content=invalid))
        assert failure.value.code == "DEVELOPMENT_RESPONSE_INVALID"
        assert "private-reply" not in str(failure.value)
        assert failure.value.__context__ is None
    received = service.receive(
        actor, context.workspace_id, authority, record.reservation.dispatch_id, response
    )
    assert received.response == response
    assert (
        service.receive(
            actor, context.workspace_id, authority, record.reservation.dispatch_id, response
        )
        == received
    )

    from app.main import create_app

    restarted = create_app(database_url=app.state.settings.database_url)
    try:
        # Reapply the same trusted operator configuration; credentials and machine
        # paths are not model evidence or development payloads.
        for key in (
            "self_build_enabled",
            "self_build_repositories_json",
            "self_build_git_executable",
            "self_build_git_sha256",
        ):
            setattr(restarted.state.settings, key, getattr(app.state.settings, key))
        from types import SimpleNamespace

        from pydantic import SecretStr

        from app.remote_control.access import RemoteControlAccess

        restarted.state.remote_control_service = SimpleNamespace(
            access=RemoteControlAccess(
                restarted.state.identity_service,
                operator.actor_id,
                SecretStr("x" * 48),
            )
        )
        recovered = DevelopmentDispatchService(restarted)
        assert (
            recovered.read(actor, context.workspace_id, authority, record.reservation.dispatch_id)
            == received
        )
        second, fresh = recovered.reserve(*args, "iteration-2")
        assert fresh and second.reservation.ordinal == 2
        recovered.receive(
            actor, context.workspace_id, authority, second.reservation.dispatch_id, result(second)
        )
        with pytest.raises(DomainError) as error:
            recovered.reserve(*args, "iteration-3")
        assert error.value.code == "DEVELOPMENT_BUDGET_EXHAUSTED"
        with recovered.repository.sessions() as session:
            assert session.get(DevelopmentAdmissionRow, context.task_id).payload == root.model_dump(
                mode="json"
            )
            assert len(session.scalars(select(DevelopmentDispatchRow)).all()) == 2
    finally:
        restarted.state.engine.dispose()
    with service.repository.sessions() as session:
        audits = session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.like("development.%"))
        ).all()
        outbox = session.scalars(
            select(OutboxEventRow).where(OutboxEventRow.event_type.like("development.%"))
        ).all()
        assert {event.sequence_number for event in audits} == {
            event.sequence_number for event in outbox
        }
        payload = json.dumps([event.payload for event in audits])
        assert "value = 1" not in payload and "value = 2" not in payload
        assert authority.lease_token not in payload and str(target) not in payload
    checkpoints = service.runtime.checkpoints_authorized(context.runtime_run_id, actor)
    assert (
        len([cp for cp in checkpoints if cp.metadata.get("schemaName") == "development-dispatch-1"])
        == 4
    )
    assert (target / "source.py").read_bytes() == b"value = 1\n"


def test_all_checkpoint_crash_gaps_reuse_records_and_uncertain_calls_never_repeat(
    development, monkeypatch
):
    app, actor, operator, authority, _, _, _, context = development
    service = DevelopmentDispatchService(app)
    policy = limits()
    plan = service.preview(actor, context.workspace_id, authority, context.selection, policy)
    acknowledge = service.acknowledge

    def crash(*args, **kwargs):
        raise RuntimeError("simulated checkpoint gap")

    monkeypatch.setattr(service, "acknowledge", crash)
    with pytest.raises(RuntimeError):
        service.admit(
            operator,
            actor,
            context.workspace_id,
            authority,
            context.selection,
            policy,
            plan.plan_hash,
        )
    monkeypatch.setattr(service, "acknowledge", acknowledge)
    root = service.admit(
        operator, actor, context.workspace_id, authority, context.selection, policy, plan.plan_hash
    )
    assert root.approval_id

    args = (actor, context.workspace_id, authority, context.selection)
    monkeypatch.setattr(service, "acknowledge", crash)
    with pytest.raises(RuntimeError):
        service.reserve(*args, "uncertain-1")
    monkeypatch.setattr(service, "acknowledge", acknowledge)
    record, fresh = service.reserve(*args, "uncertain-1")
    assert not fresh
    with pytest.raises(DomainError) as error:
        service.reserve(*args, "uncertain-2")
    assert error.value.code == "DEVELOPMENT_DISPATCH_OUTCOME_UNKNOWN"

    # A caller that retained the actual result can persist it; no model replay.
    monkeypatch.setattr(service, "acknowledge", crash)
    response = result(record)
    with pytest.raises(RuntimeError):
        service.receive(
            actor, context.workspace_id, authority, record.reservation.dispatch_id, response
        )
    monkeypatch.setattr(service, "acknowledge", acknowledge)
    received = service.receive(
        actor, context.workspace_id, authority, record.reservation.dispatch_id, response
    )
    assert received.response == response
    assert not service.reserve(*args, "uncertain-1")[1]
    assert service.reserve(*args, "next-authorized-iteration")[0].reservation.ordinal == 2


def test_admission_is_independent_exact_and_cannot_reset_budget_or_objective(development):
    app, actor, operator, authority, _, _, _, context = development
    service = DevelopmentDispatchService(app)
    policy = limits()
    plan = service.preview(actor, context.workspace_id, authority, context.selection, policy)
    for principal, expected in ((actor, plan.plan_hash), (operator, "0" * 64)):
        with pytest.raises(DomainError):
            service.admit(
                principal,
                actor,
                context.workspace_id,
                authority,
                context.selection,
                policy,
                expected,
            )
    with service.repository.sessions() as session:
        assert session.get(DevelopmentAdmissionRow, context.task_id) is None
    service.admit(
        operator, actor, context.workspace_id, authority, context.selection, policy, plan.plan_hash
    )
    changed = limits(maximum_dispatches=8)
    changed_plan = service.preview(
        actor, context.workspace_id, authority, context.selection, changed
    )
    with pytest.raises(DomainError) as error:
        service.admit(
            operator,
            actor,
            context.workspace_id,
            authority,
            context.selection,
            changed,
            changed_plan.plan_hash,
        )
    assert error.value.code == "DEVELOPMENT_ADMISSION_CONFLICT"
    with service.repository.leases._write() as session:
        session.get(TaskRow, context.task_id).original_request = "A replacement objective"
    with pytest.raises(DomainError) as error:
        service.reserve(
            actor, context.workspace_id, authority, context.selection, "changed-objective"
        )
    assert error.value.code == "DEVELOPMENT_ADMISSION_CONFLICT"


def test_changed_context_keeps_root_allowance_and_pending_response_refuses(development):
    _, actor, _, authority, _, target, reader, context = development
    service, _ = admit(development, maximum_dispatches=3, maximum_reserved_output_tokens=12288)
    args = (actor, context.workspace_id, authority, context.selection)
    first, _ = service.reserve(*args, "first")
    service.receive(
        actor, context.workspace_id, authority, first.reservation.dispatch_id, result(first)
    )
    (target / "source.py").write_bytes(b"value = 3\n")
    changed = reader.inspect(actor, context.workspace_id, authority, context.selection)
    assert changed.context_hash != context.context_hash
    second, fresh = service.reserve(*args, "second")
    assert fresh and second.reservation.ordinal == 2
    response = result(second)
    service.receive(
        actor, context.workspace_id, authority, second.reservation.dispatch_id, response
    )
    from app.development_agent.proposals import DevelopmentProposalService
    from app.models.development_agent import DevelopmentProposal

    with pytest.raises(DomainError) as error:
        DevelopmentProposalService(service.app).persist(
            actor,
            context.workspace_id,
            authority,
            context.selection,
            "stale-source-plan",
            DevelopmentProposal.model_validate_json(response.content),
        )
    assert error.value.code == "DEVELOPMENT_BEFORE_CONFLICT"
    third, fresh = service.reserve(*args, "third-repair")
    assert fresh and third.reservation.ordinal == 3
    service.receive(
        actor, context.workspace_id, authority, third.reservation.dispatch_id, result(third)
    )
    with pytest.raises(DomainError) as error:
        service.reserve(*args, "fourth")
    assert error.value.code == "DEVELOPMENT_BUDGET_EXHAUSTED"
    with pytest.raises(DomainError) as error:
        service.reserve(*args, "first")
    assert error.value.code == "DEVELOPMENT_CONTEXT_STALE"


@pytest.mark.parametrize("boundary", ["permission", "stop"])
def test_late_response_is_fenced_by_revoked_permission_and_stop(development, boundary):
    app, actor, _, authority, permission, _, _, context = development
    service, _ = admit(development)
    record, _ = service.reserve(actor, context.workspace_id, authority, context.selection, "late")
    if boundary == "permission":
        app.state.identity_service.assign_permission(
            actor.actor_id, AssignPermissionRequest(effect="deny", **permission)
        )
    else:
        with service.repository.leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(DomainError):
        service.receive(
            actor, context.workspace_id, authority, record.reservation.dispatch_id, result(record)
        )
    with service.repository.sessions() as session:
        stored = session.get(DevelopmentDispatchRow, record.reservation.dispatch_id)
        assert stored.payload["response"] is None


def test_tampered_protected_request_refuses_even_with_recomputed_projection_hash(development):
    _, actor, _, authority, _, _, _, context = development
    service, _ = admit(development)
    record, _ = service.reserve(actor, context.workspace_id, authority, context.selection, "tamper")
    with service.repository.leases._write() as session:
        stored = session.get(DevelopmentDispatchRow, record.reservation.dispatch_id)
        payload = json.loads(json.dumps(stored.payload))
        payload["reservation"]["request"]["messages"][0]["content"] = "Replacement policy"
        payload["reservation"]["request_digest"] = digest(payload["reservation"]["request"])
        stored.payload = payload
        stored.integrity_digest = digest(payload)
    with pytest.raises(DomainError) as error:
        service.read(actor, context.workspace_id, authority, record.reservation.dispatch_id)
    assert error.value.code == "DEVELOPMENT_AUDIT_INVALID"


def test_dispatch_deadline_and_original_lease_are_enforced(development, monkeypatch):
    _, actor, _, authority, _, _, _, context = development
    service, root = admit(development)
    with pytest.raises(DomainError):
        service.reserve(
            actor,
            context.workspace_id,
            authority.model_copy(update={"lease_token": "foreign"}),
            context.selection,
            "foreign",
        )

    import app.development_agent.dispatch as dispatch

    class FutureDateTime:
        @staticmethod
        def now(tz):
            return root.admitted_at + timedelta(seconds=root.plan.limits.maximum_seconds + 1)

    monkeypatch.setattr(dispatch, "datetime", FutureDateTime)
    with pytest.raises(DomainError) as error:
        service.reserve(actor, context.workspace_id, authority, context.selection, "deadline")
    assert error.value.code == "DEVELOPMENT_BUDGET_EXHAUSTED"


def test_budget_deadline_is_rechecked_at_commit_and_missing_root_checkpoint_refuses(
    development, monkeypatch
):
    _, actor, _, authority, _, _, _, context = development
    service, root = admit(development)
    import app.development_agent.dispatch as dispatch

    original_datetime = dispatch.datetime
    original_builder = dispatch.request_builder.build_request

    class FutureDateTime:
        @staticmethod
        def now(tz):
            return root.admitted_at + timedelta(seconds=root.plan.limits.maximum_seconds + 1)

    def delayed_request(*args, **kwargs):
        built = original_builder(*args, **kwargs)
        monkeypatch.setattr(dispatch, "datetime", FutureDateTime)
        return built

    monkeypatch.setattr(dispatch.request_builder, "build_request", delayed_request)
    with pytest.raises(DomainError) as error:
        service.reserve(
            actor, context.workspace_id, authority, context.selection, "expired-during-build"
        )
    assert error.value.code == "DEVELOPMENT_BUDGET_EXHAUSTED"
    with service.repository.sessions() as session:
        assert not session.scalars(select(DevelopmentDispatchRow)).all()
    monkeypatch.setattr(dispatch, "datetime", original_datetime)
    monkeypatch.setattr(dispatch.request_builder, "build_request", original_builder)
    record, _ = service.reserve(actor, context.workspace_id, authority, context.selection, "valid")

    checkpoints = service.runtime.checkpoints_authorized
    monkeypatch.setattr(
        service.runtime,
        "checkpoints_authorized",
        lambda run, principal: [
            cp
            for cp in checkpoints(run, principal)
            if cp.metadata.get("schemaName") != "development-admission-1"
        ],
    )
    with pytest.raises(DomainError) as error:
        service.receive(
            actor, context.workspace_id, authority, record.reservation.dispatch_id, result(record)
        )
    assert error.value.code == "DEVELOPMENT_CHECKPOINT_REQUIRED"
    monkeypatch.setattr(service.runtime, "checkpoints_authorized", checkpoints)

    original_event = service.creation.git.event

    def delayed_event(session, row, principal, event_type, payload):
        event = original_event(session, row, principal, event_type, payload)
        if event_type == "development.dispatch.received":
            monkeypatch.setattr(dispatch, "datetime", FutureDateTime)
        return event

    monkeypatch.setattr(service.creation.git, "event", delayed_event)
    with pytest.raises(DomainError) as error:
        service.receive(
            actor, context.workspace_id, authority, record.reservation.dispatch_id, result(record)
        )
    assert error.value.code == "DEVELOPMENT_BUDGET_EXHAUSTED"
    with service.repository.sessions() as session:
        assert (
            session.get(DevelopmentDispatchRow, record.reservation.dispatch_id).payload["response"]
            is None
        )


def test_one_dispatch_requires_one_complete_current_checkpoint_snapshot(development, monkeypatch):
    _, actor, _, authority, _, _, _, context = development
    service, _ = admit(development)
    reserved, _ = service.reserve(
        actor, context.workspace_id, authority, context.selection, "coherent"
    )
    record = service.receive(
        actor, context.workspace_id, authority, reserved.reservation.dispatch_id, result(reserved)
    )
    original = service.runtime.checkpoints_authorized
    authorize = service.runtime.read_run_authorized
    calls = []
    fault = "split"

    def fresh(run, principal):
        if fault == "withdrawn_after_read" and calls:
            raise DomainError("AUTHORITY_WITHDRAWN", "Unavailable.", 403)
        return authorize(run, principal)

    monkeypatch.setattr(service.runtime, "read_run_authorized", fresh)

    def read(run, principal):
        rows = original(run, principal)
        calls.append((run, principal))

        def phase(entry):
            if entry.metadata.get("dispatchId") == reserved.reservation.dispatch_id:
                return entry.metadata["phase"]

        if fault == "split":
            # Neither projection contains both phases. Combining the first
            # reservation and second receipt would admit a nonexistent state.
            missing = "received" if len(calls) == 1 else "reserved"
            return [entry for entry in rows if phase(entry) != missing]
        if fault == "duplicate":
            return rows + [next(entry for entry in rows if phase(entry) == "received")]
        if fault == "tamper":
            return [
                entry.model_copy(update={"integrity_digest": "sha256:" + "0" * 64})
                if phase(entry) == "reserved"
                else entry
                for entry in rows
            ]
        if fault == "denied":
            raise DomainError("AUTHORITY_WITHDRAWN", "Unavailable.", 403)
        return rows

    monkeypatch.setattr(service.runtime, "checkpoints_authorized", read)
    for case, code in [
        ("split", "DEVELOPMENT_CHECKPOINT_REQUIRED"),
        ("clean", None),
        ("duplicate", "DEVELOPMENT_CHECKPOINT_INVALID"),
        ("tamper", "DEVELOPMENT_CHECKPOINT_INVALID"),
        ("denied", "AUTHORITY_WITHDRAWN"),
        ("withdrawn_after_read", "AUTHORITY_WITHDRAWN"),
        ("clean", None),
    ]:
        fault = case
        calls.clear()
        if code is None:
            service.require_acknowledged(actor, record)
        else:
            with pytest.raises(DomainError) as caught:
                service.require_acknowledged(actor, record)
            assert caught.value.code == code
        assert calls == [(context.runtime_run_id, actor)]


def test_optional_final_lf_is_limited_to_an_exact_single_new_local_file():
    from types import SimpleNamespace

    from app.development_agent.proposals import proposal_for_plan

    path = "apps/api/tests/test_control.py"
    data = dict(
        provider="ollama",
        local_endpoint="http://127.0.0.1:11434",
        coding_profile_sha256="a" * 64,
        completion_criteria=("Add the selected test.",),
        model="qualified:4b",
        maximum_dispatches=1,
    )
    previous = DevelopmentLimits(**data)
    assert "final_lf_for_new_file" not in previous.model_dump(mode="json")
    data["final_lf_for_new_file"] = path
    policy = DevelopmentLimits(**data)
    assert policy.model_dump(mode="json")["final_lf_for_new_file"] == path
    for invalid in (
        dict(final_lf_for_new_file="test.txt"),
        dict(final_lf_for_new_file="../test.py"),
        dict(coding_profile_sha256=None),
        dict(provider="external"),
        dict(local_endpoint=None),
        dict(maximum_dispatches=2),
        dict(allow_delete=True),
    ):
        with pytest.raises(ValidationError):
            DevelopmentLimits(**(data | invalid))

    def response(text, *, extra=False, **fields):
        file = dict(path=path, text=text, operation="add", before_digest=None) | fields
        payload = dict(
            context_hash="e" * 64,
            summary="Example",
            completion_criteria=["Example"],
            files=[file, file | {"path": "two.py"}] if extra else [file],
        )
        return SimpleNamespace(content=json.dumps(payload))

    for text in ("# one", "# café", "# one\r\n", "# one\n\n", "# one\n"):
        receipt = response(text)
        before = receipt.content
        assert proposal_for_plan(receipt, previous).files[0].text == text
        expected = text if text.endswith("\n") else text + "\n"
        for _ in range(2):
            assert proposal_for_plan(receipt, policy).files[0].text == expected
            assert receipt.content == before
    for invalid in (
        response("# test", operation="modify", before_digest="b" * 64),
        response(None, operation="delete", before_digest="b" * 64),
        response("# test", path="two.py"),
        response("# test", extra=True),
        response(""),
        response("line\r"),
        response("a" * 65536),
    ):
        with pytest.raises(DomainError) as exc:
            proposal_for_plan(invalid, policy)
        assert exc.value.code == "DEVELOPMENT_PROPOSAL_INVALID"

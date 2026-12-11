"""Real native admission and commit fence with deterministic historical CI evidence."""

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.core.errors import DomainError
from app.db.models import (
    AgentPermissionAssignmentRow,
    AuditEventRow,
    IdentityPermissionRow,
    OutboxEventRow,
    SystemStateRow,
    TaskRow,
)
from app.development_agent.ci_correction import BOUND, STAGED, CiCorrectionAdmissionService
from app.development_agent.repository import DevelopmentAdmissionRow
from app.models.development_ci_correction import (
    ApproveStagedCiCorrectionAdmission,
    StageCiCorrectionAdmission,
)
from app.models.domain import Task
from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
from app.models.native_publication_correction import (
    NativePublicationCorrectionApproval,
    NativePublicationCorrectionProposal,
)
from app.models.native_publication_watch import (
    NativePublicationWatchFailure,
    NativePublicationWatchTarget,
)
from app.result_review.native_publication_correction import APPROVED, PROPOSED, _record
from tests.test_development_dispatch import limits

pytest_plugins = ["tests.test_development_agent"]


@pytest.mark.parametrize("ordinary_admission", (None, "before_stage", "after_stage"))
def test_ci_correction_stages_and_approves_one_exact_native_plan(
    development, monkeypatch, ordinary_admission
):
    app, owner, operator, authority, _, target, _, context = development
    service = CiCorrectionAdmissionService(app)
    source = NativePublicationWatchTarget(
        workspace_id="source-workspace",
        publication_id="source-publication",
        delivery_digest="a" * 64,
    )
    source_task = "task-ci-source"
    repository = app.state.repository
    with repository.session_factory.begin() as session:
        destination = session.get(TaskRow, context.task_id)
        task = Task.model_validate(destination.payload)
        repository._insert_created_task(
            session, task.model_copy(update={"id": source_task, "status": "completed"})
        )
        destination.payload = task.model_copy(
            update={"correctionOfTaskId": source_task}
        ).model_dump(mode="json")
        runtime_read = session.scalar(
            select(IdentityPermissionRow.id).where(
                IdentityPermissionRow.stable_key == "runtime.read"
            )
        )
    app.state.identity_service.assign_permission(
        owner.actor_id,
        AssignPermissionRequest(
            permission_id=runtime_read,
            effect="allow",
            resource_type="task",
            resource_id=source_task,
        ),
    )

    origin = SimpleNamespace(
        repository_id=42,
        repository_identity=context.code_state.repository_identity,
        approved_base_sha="b" * 40,
        commit_sha=context.code_state.head_sha,
    )
    item = SimpleNamespace(
        task_id=source_task,
        publication=SimpleNamespace(digest=source.delivery_digest, plan=origin, pr_number=12),
    )

    def protected_review(session, actor, workspace_id, publication_id):
        assert actor.actor_id == operator.actor_id
        assert (workspace_id, publication_id) == (source.workspace_id, source.publication_id)
        source_row = session.get(TaskRow, source_task)
        return item, source_row, Task.model_validate(source_row.payload)

    monkeypatch.setattr(app.state.native_publication_review_service, "position", protected_review)
    assert context.code_state.base_sha == origin.commit_sha
    now = datetime.now(UTC)
    proposal = _record(
        NativePublicationCorrectionProposal,
        "proposal_digest",
        task_id=source_task,
        target=source,
        repository_id=origin.repository_id,
        pr_number=12,
        delivered_commit_sha=origin.commit_sha,
        approved_base_sha=origin.approved_base_sha,
        observation_digest="c" * 64,
        failure=NativePublicationWatchFailure(
            evidence_digest="d" * 64, failed=1, timed_out=0, startup_failure=0
        ),
        operator_id=operator.actor_id,
        proposed_at=now,
    )
    approval = _record(
        NativePublicationCorrectionApproval,
        "approval_digest",
        proposal_digest=proposal.proposal_digest,
        observation_digest=proposal.observation_digest,
        operator_id=operator.actor_id,
        approved_at=now,
    )
    with app.state.task_leases._write() as session:
        for kind, record in ((PROPOSED, proposal), (APPROVED, approval)):
            service.corrections._append(session, kind, source, source_task, operator, record)
    policy = limits()
    plan = service.dispatches.preview(
        owner, context.workspace_id, authority, context.selection, policy
    )
    request = StageCiCorrectionAdmission(
        authority=authority,
        selection=context.selection,
        limits=policy,
        execution_actor_id=owner.actor_id,
        expected_plan_hash=plan.plan_hash,
        source=source,
        expected_investigation_approval_digest=approval.approval_digest,
    )
    with pytest.raises(DomainError):
        service.stage(operator, context.workspace_id, request)

    permission = app.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_build.github.observe",
            display_name="Observe original CI delivery",
            resource_type="task",
            action="observe",
        ),
    )
    observe_grant = app.state.identity_service.assign_permission(
        operator.actor_id,
        AssignPermissionRequest(
            permission_id=permission.id,
            effect="allow",
            resource_type="task",
            resource_id=source_task,
        ),
    )
    with pytest.raises(DomainError):
        service.stage(
            operator,
            context.workspace_id,
            request.model_copy(update={"expected_investigation_approval_digest": "e" * 64}),
        )

    def admit_without_stage():
        return service.dispatches.admit(
            operator,
            owner,
            context.workspace_id,
            authority,
            context.selection,
            policy,
            plan.plan_hash,
        )

    if ordinary_admission == "before_stage":
        admit_without_stage()
        with pytest.raises(DomainError):
            service.stage(operator, context.workspace_id, request)
        return

    stage = service.stage(operator, context.workspace_id, request)
    assert not stage.execution_authorized
    assert stage.plan_hash == plan.plan_hash
    assert stage.investigation_approval_digest == approval.approval_digest

    recovered = CiCorrectionAdmissionService(app)
    assert recovered.stage(operator, context.workspace_id, request) == stage
    command = ApproveStagedCiCorrectionAdmission(
        **request.model_dump(), expected_stage_digest=stage.stage_digest
    )
    if ordinary_admission == "after_stage":
        admit_without_stage()
        assert recovered.stage(operator, context.workspace_id, request) == stage
        with pytest.raises(DomainError):
            recovered.approve(operator, context.workspace_id, command)
        with repository.session_factory() as session:
            assert (
                session.scalar(select(AuditEventRow).where(AuditEventRow.event_type == BOUND))
                is None
            )
        return

    with pytest.raises(DomainError):
        recovered.approve(
            operator,
            context.workspace_id,
            command.model_copy(update={"expected_stage_digest": "f" * 64}),
        )

    original_verification = CiCorrectionAdmissionService._verify

    def revoke_inside_approval(service, session, operator, owner, context, request):
        assert any(
            isinstance(row, DevelopmentAdmissionRow) and row.task_id == context.task_id
            for row in session.new
        )
        session.get(AgentPermissionAssignmentRow, observe_grant.id).effect = "deny"
        session.flush()
        return original_verification(service, session, operator, owner, context, request)

    with monkeypatch.context() as patch:
        patch.setattr(CiCorrectionAdmissionService, "_verify", revoke_inside_approval)
        with pytest.raises(DomainError) as revoked:
            recovered.approve(operator, context.workspace_id, command)
        assert revoked.value.code == "DEVELOPMENT_CI_CORRECTION_CONFLICT"

    with repository.session_factory.begin() as session:
        assert session.get(DevelopmentAdmissionRow, context.task_id) is None
        assert session.get(AgentPermissionAssignmentRow, observe_grant.id).effect == "allow"
        session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(DomainError):
        recovered.approve(operator, context.workspace_id, command)
    with repository.session_factory.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = False
        assert session.get(DevelopmentAdmissionRow, context.task_id) is None
    admitted = recovered.approve(operator, context.workspace_id, command)
    assert admitted.plan == plan
    assert recovered.approve(operator, context.workspace_id, command) == admitted
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    with repository.session_factory() as session:
        for row in (AuditEventRow, OutboxEventRow):
            for kind in (STAGED, BOUND, "development.admitted"):
                assert (
                    session.scalar(
                        select(func.count()).select_from(row).where(row.event_type == kind)
                    )
                    == 1
                )

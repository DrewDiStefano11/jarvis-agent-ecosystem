"""Exercise actual grant use, rather than granting fixture RBAC to the caller."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.agent_runtime.errors import RuntimePermissionDeniedError
from app.core.errors import DomainError
from app.db.models import (
    AgentPermissionAssignmentRow,
    AuditEventRow,
    DevelopmentWorkspaceRow,
    IdentityPermissionRow,
    OutboxEventRow,
    SystemStateRow,
    TaskLeaseRow,
)
from app.models.agent_runtime import BeginAttemptCommand, HeartbeatCommand, StartAttemptCommand
from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
from app.models.operational_authorization import (
    OperatingHeartbeatRequest,
    RevokeOperatingPolicy,
    RuntimeGrantIntent,
    RuntimeGrantLimits,
    RuntimeGrantRequest,
    UseRuntimeGrant,
)
from app.operating_runtime_grants import GRANT_EVENT
from tests.agent_runtime_testkit import ts
from tests.test_operational_authorization import (
    approved_reservation,
    policy_request,
    signed_readback,
)
from tests.test_operational_authorization import candidate as candidate
from tests.test_operational_authorization import workspace as workspace

pytestmark = pytest.mark.parametrize("workspace", ["delegated_runtime"], indirect=True)


@pytest.fixture
def running(candidate):
    app = candidate.app
    runtime = app.state.agent_runtime_service
    actor = candidate.worker
    run = runtime.read_run_authorized(candidate.reservation.runtime_run_id, actor)
    runtime.handle_authorized(
        BeginAttemptCommand(
            run_id=run.specification.run_id,
            expected_run_version=run.version,
            command_id="grant-begin",
            timestamp=ts(3),
            executor_reference=candidate.reservation.worker_id,
        ),
        actor,
    )
    run = runtime.read_run_authorized(run.specification.run_id, actor)
    runtime.handle_authorized(
        StartAttemptCommand(
            run_id=run.specification.run_id,
            expected_run_version=run.version,
            command_id="grant-start",
            timestamp=ts(4),
            attempt_id=run.active_attempt_id,
        ),
        actor,
    )
    run = runtime.read_run_authorized(run.specification.run_id, actor)
    candidate.policy = candidate.policy.model_copy(
        update={"runtime_grants": RuntimeGrantLimits(lifetime_seconds=90, maximum_renewals=1)}
    )
    approval, workspace_request = approved_reservation(candidate)
    with app.state.task_leases._write() as session:
        rows = session.scalars(
            select(AgentPermissionAssignmentRow)
            .join(
                IdentityPermissionRow,
                IdentityPermissionRow.id == AgentPermissionAssignmentRow.permission_id,
            )
            .where(
                AgentPermissionAssignmentRow.agent_id == actor.actor_id,
                IdentityPermissionRow.stable_key.in_(("runtime.read", "runtime.execute")),
            )
        ).all()
        assert len(rows) == 2
        # Dispose of temporary fixture authority. The grant must work without it.
        for row in rows:
            row.revoked_at = datetime.now(UTC)
    intent = RuntimeGrantIntent.model_validate(
        workspace_request.model_dump(exclude={"runtime_grant_id"})
    )
    service = app.state.operating_runtime_grants
    plan = service.preview(actor, intent)
    request = RuntimeGrantRequest(
        **intent.model_dump(), expected_grant_plan_sha256=plan.plan_sha256
    )
    return SimpleNamespace(
        fixture=candidate,
        app=app,
        actor=actor,
        runtime=runtime,
        run=run,
        approval=approval,
        workspace_request=workspace_request,
        intent=intent,
        service=service,
        request=request,
    )


def grant_use(running, grant):
    return UseRuntimeGrant(**running.intent.model_dump(), grant_id=grant.grant_id)


def grant_counts(app):
    with app.state.repository.session_factory() as session:
        return tuple(
            session.scalar(
                select(func.count()).select_from(model).where(model.event_type == GRANT_EVENT)
            )
            for model in (AuditEventRow, OutboxEventRow)
        )


def test_draft_decision_binds_destination_and_command_and_revokes_with_policy(running):
    from app.github_publication.service import PublicationService
    from app.github_publication.transport import RepositoryTarget
    from app.models.operational_authorization import (
        ApproveOperatingDraft,
        OperatingDraftLimits,
        SourceValidationLimits,
    )
    from app.models.publication_lifecycle import PublicationPlan, PublicationRequest
    from app.operating_draft_publication import DRAFT_DECISION, persist, require_retained_provenance
    from app.self_build.policy import digest
    from tests.test_publication_lifecycle import plan as example_plan

    g = running.service.issue(running.actor, running.request)
    reserved = running.fixture.service.reserve_under_policy(
        running.actor, running.workspace_request.model_copy(update={"runtime_grant_id": g.grant_id})
    )
    workspace_id = reserved.workspace_id
    app = running.app
    operator = running.fixture.operator
    factory = app.state.repository.session_factory

    def live(actor, checked_workspace_id, session, *, request, publication_evidence=False):
        assert checked_workspace_id == workspace_id
        return session.get(DevelopmentWorkspaceRow, workspace_id), running.run.active_attempt_id

    def check_operator(actor, row, session):
        assert actor.actor_id == operator.actor_id != row.actor_id

    native = SimpleNamespace(
        app=app,
        repository=app.state.self_build_native_commit_service.repository,
        preparation=SimpleNamespace(runtime=running.runtime, live=live, operator=check_operator),
    )
    target = RepositoryTarget(
        repository_id=1, owner="example", name="jarvis", base_branch="main", branch_prefix="codex/"
    )
    service = PublicationService(native, target=target, publisher_ids=(42,), validation=None)
    service.permission = lambda actor, row, session: None
    payload = example_plan().model_dump(mode="json", exclude={"plan_hash"})
    payload.update(
        workspace_id=workspace_id,
        actor_id=running.actor.actor_id,
        task_id=reserved.plan.task_id,
        attempt_id=running.run.active_attempt_id,
        runtime_run_id=running.intent.runtime_run_id,
        repository_identity="github.com/example/jarvis",
        approved_base_sha=running.intent.base_sha,
        parent_sha=running.intent.base_sha,
        implementation_policy_digest=service.policy_digest,
        branch="codex/automated/job",
    )
    publication = PublicationPlan(**payload, plan_hash=digest(payload))
    policy = running.fixture.policy.model_copy(
        update={
            "source_validation": SourceValidationLimits(
                allowed_paths=("docs/example.md",),
                allowed_gates=("repository_integrity",),
                validation_policy_sha256="1" * 64,
                lifetime_seconds=60,
            ),
            "native_commit_lifetime_seconds": 60,
            "draft_publication": OperatingDraftLimits(
                repository_id=1,
                base_branch="main",
                branch_prefix="codex/automated/",
                publisher_policy_sha256=service.policy_digest,
                lifetime_seconds=60,
            ),
        }
    )
    auth = running.fixture.authorization
    approved = auth.approve(operator, policy_request(policy))
    receipt = auth.accept_readback(operator, signed_readback(running.fixture, approved))
    intent = running.intent.model_copy(
        update={
            "policy_id": approved.policy_id,
            "receipt_id": receipt.receipt_id,
        }
    )
    grant = running.service.issue(
        running.actor,
        RuntimeGrantRequest(
            **intent.model_dump(),
            expected_grant_plan_sha256=running.service.preview(running.actor, intent).plan_sha256,
        ),
    )
    assert grant.record.plan.uses == (
        "runtime.read",
        "runtime.heartbeat",
        "workspace.reserve",
        "source.validate",
        "git.commit",
        "github.draft",
    )
    request = ApproveOperatingDraft(
        **intent.model_dump(),
        grant_id=grant.grant_id,
        command_id="draft",
        native_command_id=publication.native_command_id,
        validation_journal_id=publication.validation_journal_id,
        expected_publication_plan_hash=publication.plan_hash,
    )
    # Traverse the real router and native history reader with no standing
    # runtime.read or runtime.execute. This workspace has no native commit yet.
    identity = app.state.identity_service
    for key in ("self_build.github.publish", "self_build.git.commit.create"):
        permission_id = identity.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key=key, display_name=key, resource_type="task", action=key
            ),
        ).id
        identity.assign_permission(
            running.actor.actor_id,
            AssignPermissionRequest(
                permission_id=permission_id,
                resource_type="task",
                resource_id=reserved.plan.task_id,
                effect="allow",
            ),
        )
    actual_service = PublicationService(
        app.state.self_build_native_commit_service,
        target=target,
        publisher_ids=(42,),
        validation=None,
    )
    app.state.github_publication_service = actual_service
    prefix = f"/api/self-build/workspaces/{workspace_id}/publication"
    headers = {"x-jarvis-actor-id": running.actor.actor_id}
    with TestClient(app) as client:
        request_json = request.model_dump(mode="json")
        response = client.post(prefix + "/operating-policy", json=request_json, headers=headers)
        assert response.status_code == 404, response.text
        assert response.json()["error"]["code"] == "GIT_COMMIT_EXECUTION_NOT_FOUND"
        assert (
            client.post(
                prefix + "/preview",
                json={
                    "native_command_id": request.native_command_id,
                    "validation_journal_id": request.validation_journal_id,
                },
                headers=headers,
            ).status_code
            == 403
        )
        invalid = client.post(
            prefix + "/operating-policy",
            json={**request_json, "grant_id": "foreign-grant"},
            headers=headers,
        )
        assert invalid.json()["error"]["code"] == "OPERATING_RUNTIME_GRANT_REQUIRED"

    decision = persist(service, running.actor, publication, request, lambda **_: None)
    assert persist(service, running.actor, publication, request, lambda **_: None) == decision
    execution = PublicationRequest(
        command_id=request.command_id,
        expected_plan_hash=publication.plan_hash,
        approval_id=decision["approval_id"],
        worker_id=intent.worker_id,
        lease_token=intent.lease_token,
    )
    with factory() as session:
        event = session.get(AuditEventRow, execution.approval_id)
        assert event.event_type == DRAFT_DECISION
        assert intent.lease_token not in str(event.payload)
        assert service.live(running.actor, execution, publication, session).id == workspace_id
        with pytest.raises(DomainError):
            service.live(
                running.actor,
                execution.model_copy(update={"command_id": "another-draft"}),
                publication,
                session,
            )
    with pytest.raises(DomainError):
        foreign = {**payload, "branch": "codex/foreign/job"}
        persist(
            service,
            running.actor,
            PublicationPlan(**foreign, plan_hash=digest(foreign)),
            request,
            lambda **_: None,
        )
    auth.revoke(
        operator,
        approved.policy_id,
        RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
    )
    with factory() as session, pytest.raises(DomainError) as revoked:
        service.live(running.actor, execution, publication, session)
    assert revoked.value.code == "OPERATING_POLICY_REVOKED"
    with factory() as session:
        row = session.get(DevelopmentWorkspaceRow, workspace_id)
        event = session.get(AuditEventRow, execution.approval_id)
        require_retained_provenance(
            service, session, event, running.actor, row, publication, execution
        )


def test_runtime_grant_permits_only_fenced_native_use_and_workspace_reservation(running):
    result = running.service.issue(running.actor, running.request)
    use = grant_use(running, result)
    assert running.service.read_run(running.actor, use) == running.run
    command = HeartbeatCommand(
        run_id=running.intent.runtime_run_id,
        expected_run_version=running.run.version,
        command_id="grant-heartbeat",
        timestamp=ts(5),
        attempt_id=running.run.active_attempt_id,
    )
    with pytest.raises(RuntimePermissionDeniedError):
        running.runtime.handle_authorized(command, running.actor)
    request = OperatingHeartbeatRequest(**use.model_dump(), command=command)
    with TestClient(running.app) as client:
        response = client.post(
            "/api/operating-runtime/heartbeat",
            json=request.model_dump(mode="json"),
            headers={"x-jarvis-actor-id": running.actor.actor_id},
        )
    assert response.status_code == 200, response.text
    assert running.service.read_run(running.actor, use).last_heartbeat_at == ts(5)
    workspace_request = running.workspace_request.model_copy(
        update={"runtime_grant_id": result.grant_id}
    )
    workspace = running.fixture.service.reserve_under_policy(running.actor, workspace_request)
    assert workspace.plan.runtime_run_id == command.run_id
    assert grant_counts(running.app) == (1, 1)
    with running.app.state.repository.session_factory() as session:
        assert running.intent.lease_token not in str(
            session.get(AuditEventRow, result.grant_id).payload
        )


def test_concurrent_issue_and_renewal_are_single_use_and_survive_service_restart(running):
    with ThreadPoolExecutor(max_workers=2) as pool:
        calls = [
            pool.submit(running.service.issue, running.actor, running.request) for _ in range(2)
        ]
        first, duplicate = [call.result(timeout=20) for call in calls]
    assert first == duplicate
    renewal = running.request.model_copy(update={"previous_grant_id": first.grant_id})
    from app.operating_runtime_grants import OperatingRuntimeGrants

    restarted = OperatingRuntimeGrants(running.app)
    second = restarted.issue(running.actor, renewal)
    assert second == restarted.issue(running.actor, renewal)
    assert second.grant_id != first.grant_id
    assert second.record.expires_at > first.record.expires_at
    with pytest.raises(DomainError, match="Current independent") as error:
        restarted.read_run(running.actor, grant_use(running, first))
    assert error.value.code == "OPERATING_RUNTIME_GRANT_REQUIRED"
    with pytest.raises(DomainError) as error:
        restarted.issue(
            running.actor, renewal.model_copy(update={"previous_grant_id": second.grant_id})
        )
    assert error.value.code == "OPERATING_RUNTIME_RENEWALS_EXHAUSTED"
    assert grant_counts(running.app) == (2, 2)


@pytest.mark.parametrize(
    ("reason", "code"),
    [
        ("policy", "OPERATING_POLICY_REVOKED"),
        ("stop", "OPERATING_POLICY_STOPPED"),
        ("lease", "TASK_LEASE_LOST"),
        ("expiry", "OPERATING_RUNTIME_GRANT_EXPIRED"),
        ("malformed", "OPERATING_RUNTIME_GRANT_HISTORY_INVALID"),
    ],
)
def test_grant_use_and_renewal_fail_closed(running, monkeypatch, reason, code):
    result = running.service.issue(running.actor, running.request)
    use = grant_use(running, result)
    if reason == "policy":
        running.fixture.authorization.revoke(
            running.fixture.operator,
            running.approval.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=running.approval.policy_sha256),
        )
    elif reason == "expiry":
        from app import operating_runtime_grants

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return result.record.expires_at.astimezone(tz)

        monkeypatch.setattr(operating_runtime_grants, "datetime", Clock)
    else:
        with running.app.state.task_leases._write() as session:
            if reason == "stop":
                session.get(SystemStateRow, 1).emergency_stop = True
            elif reason == "lease":
                session.get(
                    TaskLeaseRow, result.record.plan.task_id
                ).lease_token = "successor-token"
            elif reason == "malformed":
                row = session.get(AuditEventRow, result.grant_id)
                row.payload = row.payload | {
                    "payload": row.payload["payload"] | {"record_sha256": "0" * 64}
                }
    with pytest.raises(DomainError) as error:
        running.service.read_run(running.actor, use)
    assert error.value.code == code
    with pytest.raises(DomainError):
        running.service.issue(
            running.actor, running.request.model_copy(update={"previous_grant_id": result.grant_id})
        )
    assert grant_counts(running.app) == (1, 1)


def test_explicit_runtime_deny_overrides_policy(running):
    grant = running.service.issue(running.actor, running.request)
    with running.app.state.repository.session_factory() as session:
        permission = session.scalar(
            select(IdentityPermissionRow).where(
                IdentityPermissionRow.stable_key == "runtime.execute"
            )
        )
    running.app.state.identity_service.assign_permission(
        running.actor.actor_id,
        AssignPermissionRequest(
            permission_id=permission.id,
            effect="deny",
            resource_type="task",
            resource_id=grant.record.plan.task_id,
        ),
    )
    with pytest.raises(DomainError) as error:
        running.service.read_run(running.actor, grant_use(running, grant))
    assert error.value.code == "OPERATING_RUNTIME_PERMISSION_DENIED"


def test_revocation_between_heartbeat_admission_and_commit_prevents_effect(running, monkeypatch):
    grant = running.service.issue(running.actor, running.request)
    heartbeat = HeartbeatCommand(
        run_id=running.intent.runtime_run_id,
        expected_run_version=running.run.version,
        command_id="heartbeat-revoked-during-write",
        timestamp=ts(5),
        attempt_id=running.run.active_attempt_id,
    )
    handle = running.runtime.handle_leased_policy_heartbeat

    def revoke_then_handle(*args, **kwargs):
        running.fixture.authorization.revoke(
            running.fixture.operator,
            running.approval.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=running.approval.policy_sha256),
        )
        return handle(*args, **kwargs)

    monkeypatch.setattr(running.runtime, "handle_leased_policy_heartbeat", revoke_then_handle)
    with pytest.raises(DomainError) as error:
        running.service.heartbeat(running.actor, grant_use(running, grant), heartbeat)
    assert error.value.code == "OPERATING_POLICY_REVOKED"
    assert running.runtime.repository.load_run(heartbeat.run_id) == running.run


def test_denies_changed_exact_plan_foreign_actor_and_missing_policy_opt_in(running):
    with pytest.raises(DomainError) as error:
        running.service.issue(
            running.actor,
            running.request.model_copy(update={"expected_grant_plan_sha256": "0" * 64}),
        )
    assert error.value.code == "OPERATING_RUNTIME_GRANT_PLAN_CHANGED"
    with pytest.raises(DomainError) as error:
        running.service.issue(running.fixture.operator, running.request)
    assert error.value.code == "OPERATING_RUNTIME_OWNER_REQUIRED"
    policy = running.fixture.policy.model_copy(update={"runtime_grants": None})
    approval = running.fixture.authorization.approve(
        running.fixture.operator, policy_request(policy)
    )
    proof = running.fixture.authorization.accept_readback(
        running.fixture.operator, signed_readback(running.fixture, approval)
    )
    with pytest.raises(DomainError) as error:
        running.service.preview(
            running.actor,
            running.intent.model_copy(
                update={"policy_id": approval.policy_id, "receipt_id": proof.receipt_id}
            ),
        )
    assert error.value.code == "OPERATING_RUNTIME_GRANTS_DISABLED"
    assert grant_counts(running.app) == (0, 0)

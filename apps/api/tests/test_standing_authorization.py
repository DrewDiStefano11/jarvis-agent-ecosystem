"""Native scheduled development can receive finite authority without operator round trips."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, OutboxEventRow, SystemStateRow
from app.models.agent_runtime import BeginAttemptCommand, StartAttemptCommand
from app.models.operational_authorization import (
    OperatingDraftLimits,
    RevokeOperatingPolicy,
    RuntimeGrantIntent,
    RuntimeGrantLimits,
    RuntimeGrantRequest,
    SourceValidationLimits,
    StandingDevelopment,
    StandingIntent,
    VerifierTrust,
)
from app.operational_authorization import DECISION_ISSUER, POLICY_APPROVED
from app.self_build.policy import digest
from tests import test_self_build_workspaces
from tests.agent_runtime_testkit import ts
from tests.test_operational_authorization import candidate as candidate
from tests.test_operational_authorization import (
    policy_request,
    reservation_request,
    signed_readback,
)
from tests.test_operational_authorization import workspace as workspace

DOC = "docs/premium-ui-shell.md"


@pytest.fixture(autouse=True)
def live_deadline(monkeypatch):
    original = test_self_build_workspaces.make_spec

    def current(**kwargs):
        return original(**kwargs).model_copy(
            update={"deadline": datetime.now(UTC) + timedelta(hours=2)}
        )

    monkeypatch.setattr(test_self_build_workspaces, "make_spec", current)


def start(c):
    service = c.app.state.agent_runtime_service
    actor = c.worker
    run = service.read_run_authorized(c.reservation.runtime_run_id, actor)
    service.handle_authorized(
        BeginAttemptCommand(
            run_id=run.specification.run_id,
            expected_run_version=run.version,
            command_id="standing-begin",
            timestamp=ts(3),
            executor_reference=c.reservation.worker_id,
        ),
        actor,
    )
    run = service.read_run_authorized(run.specification.run_id, actor)
    service.handle_authorized(
        StartAttemptCommand(
            run_id=run.specification.run_id,
            expected_run_version=run.version,
            command_id="standing-start",
            timestamp=ts(4),
            attempt_id=run.active_attempt_id,
        ),
        actor,
    )
    return StandingIntent(**c.reservation.model_dump(exclude={"approval_id"}))


def configure(c, **updates):
    scope = StandingDevelopment(
        sponsor_id=c.operator.actor_id,
        runtime_actor_id=c.worker.actor_id,
        base_sha=c.policy.base_sha,
        repository_id=c.policy.repository_id,
        repository_policy_digest=c.policy.repository_policy_digest,
        runtime_grants=RuntimeGrantLimits(lifetime_seconds=120, maximum_renewals=10),
        source_validation=SourceValidationLimits(
            allowed_paths=(DOC,),
            allowed_gates=("repository_integrity",),
            validation_policy_sha256="c" * 64,
            lifetime_seconds=600,
        ),
        coding_profiles=("8" * 64,),
        native_commit_lifetime_seconds=600,
        draft_publication=OperatingDraftLimits(
            repository_id=1234,
            base_branch="main",
            branch_prefix="codex/jarvis-",
            publisher_policy_sha256="6" * 64,
            lifetime_seconds=300,
        ),
    )
    scope = StandingDevelopment.model_validate(scope.model_dump() | updates)
    c.trust = VerifierTrust.model_validate(c.trust.model_dump() | {"standing": scope})
    c.app.state.settings.operating_verifier_trust_json = c.trust.model_dump_json()
    return scope


def reserve(c, request, approval):
    signed = signed_readback(c, approval)
    auth = c.authorization
    receipt = auth.accept_standing_readback(c.worker, signed)
    assert auth.accept_standing_readback(c.worker, signed) == receipt
    work = reservation_request(c, approval, receipt.receipt_id)
    intent = RuntimeGrantIntent.model_validate(work.model_dump(exclude={"runtime_grant_id"}))
    grants = c.app.state.operating_runtime_grants
    plan = grants.preview(c.worker, intent)
    grant = grants.issue(
        c.worker,
        RuntimeGrantRequest(**intent.model_dump(), expected_grant_plan_sha256=plan.plan_sha256),
    )
    assert "workspace.develop" in grant.record.plan.uses
    work = work.model_copy(update={"runtime_grant_id": grant.grant_id})
    result = c.service.reserve_under_policy(c.worker, work)
    assert result.plan.plan_hash == request.expected_plan_hash
    return work, grant, result


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_standing_child_derives_finite_authority_and_reuses_grant_and_outbox(candidate):
    c = candidate
    intent = start(c)
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.worker, intent)
    scope = configure(c)
    with TestClient(c.app) as client:
        response = client.post(
            "/api/operating-runtime/standing",
            headers={"X-Jarvis-Actor-Id": c.worker.actor_id},
            json=intent.model_dump(mode="json"),
        )
        assert response.status_code == 200, response.text
    approval = c.authorization.issue_standing(c.worker, intent)
    assert response.json()["data"]["policy_id"] == approval.policy_id
    assert approval.approved_by == c.operator.actor_id
    assert approval.policy.standing_evidence_sha256
    assert approval.policy.source_validation == scope.source_validation
    assert approval.policy.expires_at <= approval.approved_at + timedelta(hours=1)
    assert approval.policy.verifier_trust_sha256 == digest(c.trust.model_dump(mode="json"))
    with pytest.raises(DomainError):
        c.authorization.approve(c.operator, policy_request(approval.policy))
    with c.app.state.repository.session_factory() as session:
        event = session.get(AuditEventRow, approval.policy_id)
        assert event.actor == DECISION_ISSUER
        assert event.event_type == POLICY_APPROVED
        assert (
            session.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.event_type == POLICY_APPROVED)
            )
            == 1
        )
    signed = signed_readback(c, approval)
    with pytest.raises(DomainError):
        c.authorization.accept_standing_readback(
            c.worker, signed.model_copy(update={"signature": "0" * 128})
        )
    with pytest.raises(DomainError):
        c.authorization.accept_standing_readback(c.operator, signed)
    work, _, _ = reserve(c, intent, approval)
    c.authorization.revoke(
        c.operator,
        approval.policy_id,
        RevokeOperatingPolicy(expected_policy_sha256=approval.policy_sha256),
    )
    with pytest.raises(DomainError):
        c.service.reserve_under_policy(c.worker, work)
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.worker, intent)


def test_standing_cannot_adopt_an_unreviewed_arbitrary_task(candidate):
    c = candidate
    intent = start(c)
    configure(c)
    with pytest.raises(DomainError, match=".*") as error:
        c.authorization.issue_standing(c.worker, intent)
    assert error.value.code == "STANDING_REVIEW_REQUIRED"


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_scope_is_pinned_by_trust_and_can_be_withdrawn_immediately(candidate):
    c = candidate
    intent = start(c)
    scope = configure(c)
    for changed in (
        {"base_sha": "b" * 40},
        {"expected_plan_hash": "4" * 64},
        {"worker_id": "wrong"},
        {"lease_token": "wrong"},
    ):
        with pytest.raises(DomainError):
            c.authorization.issue_standing(c.worker, intent.model_copy(update=changed))
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.operator, intent)
    approval = c.authorization.issue_standing(c.worker, intent)
    with c.app.state.task_leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.worker, intent)
    with c.app.state.task_leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = False
    c.app.state.settings.operating_verifier_trust_json = c.trust.model_dump_json(
        exclude={"standing"}
    )
    with pytest.raises(DomainError):
        c.authorization.accept_standing_readback(c.worker, signed_readback(c, approval))
    for path in ("apps/api/app/routine_changes.py", "docs/operating-release-acceptance.md"):
        with pytest.raises(ValidationError):
            configure(
                c,
                source_validation=scope.source_validation.model_dump() | {"allowed_paths": (path,)},
            )
    with pytest.raises(ValidationError):
        configure(c, sponsor_id=c.worker.actor_id)
    with pytest.raises(ValidationError):
        configure(c, sponsor_id=c.trust.verifier_id)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_grant_monitor_renews_only_live_exact_authority(candidate):
    from app.models.operational_authorization import UseRuntimeGrant
    from app.operating_development import GrantMonitor

    c = candidate
    intent = start(c)
    configure(c)
    approved = c.authorization.issue_standing(c.worker, intent)
    work, grant, _ = reserve(c, intent, approved)
    original = UseRuntimeGrant(
        **work.model_dump(exclude={"runtime_grant_id"}), grant_id=grant.grant_id
    )
    monitor = GrantMonitor(c.app, c.worker, original)
    assert monitor.current == original
    assert monitor.remaining() > 0
    monitor.renew()
    assert monitor.current.grant_id != grant.grant_id
    assert monitor.current.model_dump(exclude={"grant_id"}) == original.model_dump(
        exclude={"grant_id"}
    )
    with pytest.raises(DomainError):
        GrantMonitor(c.app, c.worker, original)
    c.authorization.revoke(
        c.operator,
        approved.policy_id,
        RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
    )
    with pytest.raises(DomainError):
        monitor.renew()

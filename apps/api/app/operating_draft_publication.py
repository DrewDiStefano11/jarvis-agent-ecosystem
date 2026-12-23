"""One policy-backed draft publication for an exact committed validation plan."""

from datetime import UTC, datetime, timedelta

from app.db.models import AuditEventRow
from app.models.operational_authorization import DraftPublicationDecision, RuntimeGrantIntent
from app.operational_authorization import DECISION_ISSUER, deny
from app.self_build.policy import digest

DRAFT_DECISION = "github.publication.policy_approved"


def require_scope(approved, row, plan):
    limits = approved.policy.draft_publication
    if (
        limits is None
        or limits.repository_id != plan.repository_id
        or limits.base_branch != plan.base_branch
        or len(plan.branch) <= len(limits.branch_prefix)
        or not plan.branch.startswith(limits.branch_prefix)
        or limits.publisher_policy_sha256 != plan.implementation_policy_digest
        or plan.expected_remote_sha is not None
        or approved.policy.repository_id != row.repository_id
        or approved.policy.base_sha != plan.validation_base_sha
    ):
        deny("OPERATING_DRAFT_SCOPE_DENIED")
    return limits


def _sponsor(service, session, row, identity):
    operator = service.native.preparation.runtime.authorizer.authenticate(identity)
    service.native.preparation.operator(operator, row, session)
    service.permission(operator, row, session)


def _recorded_decision(event, owner_id, row, plan, request):
    try:
        payload = event.payload["payload"]
        checked = DraftPublicationDecision.model_validate(payload["decision"])
        if (
            event.event_type != DRAFT_DECISION
            or event.actor != DECISION_ISSUER
            or event.task_id != row.task_id
            or owner_id != row.actor_id
            or checked.approved_by == row.actor_id
            or checked.runtime_run_id != row.runtime_run_id
            or checked.repository_id != row.repository_id
            or checked.base_sha != row.plan_json["base_sha"]
            or checked.expected_plan_hash != row.plan_json["plan_hash"]
            or checked.worker_id != row.worker_id
            or checked.worker_id != request.worker_id
            or checked.command_id != request.command_id
            or checked.publication_plan_hash != plan.plan_hash
            or payload["policy_id"] != checked.policy_id
            or payload["expiresAt"] != checked.expires_at.isoformat()
            or payload["plan"] != plan.model_dump(mode="json")
            or payload["decision_sha256"]
            != digest({key: value for key, value in payload.items() if key != "decision_sha256"})
            or checked.issued_at >= checked.expires_at
        ):
            deny("OPERATING_DRAFT_DECISION_INVALID")
    except (AttributeError, KeyError, TypeError, ValueError):
        deny("OPERATING_DRAFT_DECISION_INVALID")
    return checked


def _require_policy_binding(session, event, row, plan, checked, approved):
    origin = session.get(AuditEventRow, approved.policy_id)
    limits = require_scope(approved, row, plan)
    if (
        origin is None
        or checked.policy_sha256 != approved.policy_sha256
        or checked.approved_by != approved.approved_by
        or event.event_session_id != origin.event_session_id
        or event.sequence_number <= origin.sequence_number
        or not approved.approved_at
        <= checked.issued_at
        < checked.expires_at
        <= approved.policy.expires_at
        or checked.expires_at - checked.issued_at > timedelta(seconds=limits.lifetime_seconds)
    ):
        deny("OPERATING_DRAFT_DECISION_INVALID")


def require_retained_provenance(service, session, event, actor, row, plan, request):
    require_retained_owner(service, session, event, actor.actor_id, row, plan, request)


def require_retained_owner(service, session, event, owner_id, row, plan, request):
    """Compare immutable prior owner data without granting it execution authority."""
    if request.expected_plan_hash != plan.plan_hash:
        deny("OPERATING_DRAFT_DECISION_INVALID")
    checked = _recorded_decision(event, owner_id, row, plan, request)
    approved = service.native.app.state.operating_authorization.approval_record(
        session, checked.policy_id, allow_stop=True
    )
    _require_policy_binding(session, event, row, plan, checked, approved)


def _decision(service, session, event, actor, row, plan, request):
    app = service.native.app
    now = datetime.now(UTC)
    checked = _recorded_decision(event, actor.actor_id, row, plan, request)
    if not checked.issued_at <= now < checked.expires_at:
        deny("OPERATING_DRAFT_DECISION_INVALID")
    approved, _ = app.state.operating_authorization.current(session, checked.policy_id, now)
    _require_policy_binding(session, event, row, plan, checked, approved)
    service.configured(plan)
    _sponsor(service, session, row, checked.approved_by)
    intent = RuntimeGrantIntent(
        policy_id=checked.policy_id,
        receipt_id=checked.receipt_id,
        repository_id=checked.repository_id,
        runtime_run_id=checked.runtime_run_id,
        base_sha=checked.base_sha,
        expected_plan_hash=checked.expected_plan_hash,
        worker_id=checked.worker_id,
        lease_token=request.lease_token,
    )
    app.state.operating_runtime_grants.require_current_plan(
        session, actor, intent, checked.runtime_grant_plan_sha256, "github.draft"
    )
    return checked


def require_live(service, session, event, actor, row, plan, request):
    _decision(service, session, event, actor, row, plan, request)


def persist(service, actor, plan, request, guard):
    native = service.native
    authorization = native.app.state.operating_authorization
    grants = native.app.state.operating_runtime_grants
    with native.repository.leases._write() as session:
        row, attempt, *_ = service._live_owner(actor, plan.workspace_id, session, request=request)
        service.permission(actor, row, session)
        grant, _ = grants.require(session, actor, request, request.grant_id, "github.draft")
        now = datetime.now(UTC)
        approved, _ = authorization.current(session, request.policy_id, now)
        _sponsor(service, session, row, approved.approved_by)
        limits = require_scope(approved, row, plan)
        service.configured(plan)
        if (
            request.expected_publication_plan_hash != plan.plan_hash
            or attempt != plan.attempt_id
            or row.task_id != plan.task_id
            or actor.actor_id != plan.actor_id
            or row.runtime_run_id != request.runtime_run_id
        ):
            deny("OPERATING_DRAFT_PLAN_CHANGED")
        expiry = min(approved.policy.expires_at, now + timedelta(seconds=limits.lifetime_seconds))
        checked = DraftPublicationDecision(
            policy_id=approved.policy_id,
            policy_sha256=approved.policy_sha256,
            approved_by=approved.approved_by,
            receipt_id=request.receipt_id,
            repository_id=request.repository_id,
            runtime_run_id=request.runtime_run_id,
            base_sha=request.base_sha,
            expected_plan_hash=request.expected_plan_hash,
            worker_id=request.worker_id,
            runtime_grant_plan_sha256=grant.record.plan_sha256,
            command_id=request.command_id,
            publication_plan_hash=plan.plan_hash,
            issued_at=now,
            expires_at=expiry,
        )
        prior = authorization.linked_event(
            session, approved, DRAFT_DECISION, decision_task_id=row.task_id
        )
        if prior is not None:
            original = _decision(service, session, prior, actor, row, plan, request)
            if original != checked.model_copy(
                update={
                    "issued_at": original.issued_at,
                    "expires_at": original.expires_at,
                }
            ):
                deny("OPERATING_DRAFT_DECISION_SPENT")
            identifier, expiry = prior.id, original.expires_at
        else:
            data = dict(
                policy_id=approved.policy_id,
                plan=plan.model_dump(mode="json"),
                decision=checked.model_dump(mode="json"),
                expiresAt=expiry.isoformat(),
            )
            identifier = authorization.emit(
                session,
                DRAFT_DECISION,
                row.task_id,
                DECISION_ISSUER,
                {**data, "decision_sha256": digest(data)},
            )
        guard(check_authority=False)
        service.configured(plan)
    native.repository.leases.repository.refresh_event_cursor()
    return dict(
        approval_id=identifier, approved_by=approved.approved_by, expires_at=expiry, plan=plan
    )

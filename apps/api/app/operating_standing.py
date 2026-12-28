"""Issue bounded operating policies from protected scope and native scheduled evidence."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from secrets import token_hex

from sqlalchemy import select

from app.db.models import (
    AgentRuntimeAttemptRow,
    AgentRuntimeRunRow,
    AuditEventRow,
    IdentityAgentRow,
    ModelExecutionRow,
    ResultReviewRow,
    TaskAttemptRow,
    TaskLeaseRow,
    TaskRow,
)
from app.models.agent_runtime import AgentRunSnapshot
from app.models.operational_authorization import ApprovedOperatingPolicy, OperatingPolicy
from app.operational_authorization import DECISION_ISSUER, POLICY_APPROVED, deny
from app.self_build.policy import digest
from app.self_improvement.backlog_repository import ImprovementBacklogRepository

REVIEW_ACCEPTED = "operating_policy.scheduled_review"


def review_message(authorization, session, task_id, trust):
    """Canonical independent reviewer input. No authority derives from a local actor header."""
    app = authorization.app
    state = authorization.system(session)
    scope = trust.standing
    if scope is None or trust != authorization.trust():
        deny("STANDING_AUTHORITY_CHANGED")
    evidence, analysis = ImprovementBacklogRepository.development_evidence_and_analysis(
        session, task_id
    )
    if (
        evidence is None
        or analysis is None
        or evidence.reviewed_plan is None
        or evidence.reviewed_plan.development_task_id != task_id
        or evidence.entry.priority in {"critical", "high"}
        or evidence.proposal.risk == "high"
        or evidence.proposal.priority in {"critical", "high"}
        or any(item.hard_gate for item in evidence.observations)
    ):
        deny("STANDING_REVIEW_REQUIRED")
    if analysis.baseline.repo_sha != scope.base_sha:
        deny("STANDING_BASE_CHANGED")
    # Reuse the result reviewer's existing provisioned identity and RBAC.
    # A dual-role worker must never convert its own review into authority.
    review = session.get(ResultReviewRow, evidence.reviewed_plan.review_id)
    execution = session.get(ModelExecutionRow, review.execution_id) if review else None
    planner = session.get(AgentRuntimeRunRow, execution.runtime_run_id) if execution else None
    reviewer = session.get(IdentityAgentRow, review.actor_id) if review else None
    if (
        planner is None
        or reviewer is None
        or reviewer.stable_key != "local-result-reviewer"
        or reviewer.agent_type != "reviewer"
        or not reviewer.is_enabled
        or reviewer.lifecycle_state != "active"
        or reviewer.id
        in {scope.runtime_actor_id, scope.sponsor_id, execution.target_agent_id, planner.agent_id}
    ):
        deny("STANDING_REVIEW_REQUIRED")
    app.state.result_review_service.authorize(
        reviewer.id, execution.task_id, review=True, session=session
    )
    task = session.get(TaskRow, task_id)
    binding = {
        "event_session": state.event_session_id,
        "trust_sha256": digest(trust.model_dump(mode="json")),
        "task": {
            "id": task_id,
            "parent": task.parent_task_id,
            "title": task.title,
            "description": task.description,
            "request": task.original_request,
            "project": task.project_id,
            "priority": task.priority,
        },
        "review": review.payload,
        "reason": review.reason,
        "reviewer": reviewer.id,
        "planner": planner.agent_id,
        "planner_run": planner.run_id,
        "target": execution.target_agent_id,
        "evidence": evidence.model_dump(mode="json"),
    }
    return (
        b"jarvis-standing-review-accept-v1\0"
        + json.dumps(binding, sort_keys=True, separators=(",", ":")).encode()
    )


def _proof(authorization, session, task_id, trust, signature):
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    message = review_message(authorization, session, task_id, trust)
    try:
        if not isinstance(signature, str) or len(signature) != 128:
            deny("STANDING_REVIEW_SIGNATURE_REQUIRED")
        key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(trust.standing.reviewer_public_key))
        key.verify(bytes.fromhex(signature), message)
    except (InvalidSignature, ValueError):
        deny("STANDING_REVIEW_SIGNATURE_REQUIRED")
    if authorization.trust() != trust:
        deny("STANDING_AUTHORITY_CHANGED")
    return {"binding_sha256": sha256(message).hexdigest(), "signature": signature}


def _receipt(session, task_id):
    rows = session.scalars(
        select(AuditEventRow)
        .where(AuditEventRow.event_type == REVIEW_ACCEPTED, AuditEventRow.task_id == task_id)
        .limit(2)
    ).all()
    if len(rows) > 1 or (rows and rows[0].actor != DECISION_ISSUER):
        deny("STANDING_REVIEW_INVALID")
    return rows[0] if rows else None


def accept_review(authorization, task_id, signature):
    """Host-only delivery of a detached signature from a separately protected reviewer."""
    with authorization.leases._write() as session:
        trust = authorization.trust()
        proof = _proof(authorization, session, task_id, trust, signature)
        prior = _receipt(session, task_id)
        if prior is not None:
            if (
                prior.payload.get("payload") != proof
                or prior.event_session_id != authorization.system(session).event_session_id
            ):
                deny("STANDING_REVIEW_INVALID")
            return prior.id
        identifier = authorization.emit(session, REVIEW_ACCEPTED, task_id, DECISION_ISSUER, proof)
    authorization.leases.repository.refresh_event_cursor()
    return identifier


def _lineage(session, task_id, scope, app):
    authorization = app.state.operating_authorization
    trust = authorization.trust()
    if scope != trust.standing:
        deny("STANDING_AUTHORITY_CHANGED")
    receipt = _receipt(session, task_id)
    try:
        payload = receipt.payload["payload"] if receipt else {}
        signature = payload.get("signature")
    except (AttributeError, KeyError, TypeError):
        deny("STANDING_REVIEW_INVALID")
    proof = _proof(authorization, session, task_id, trust, signature)
    if (
        receipt is None
        or receipt.event_session_id != authorization.system(session).event_session_id
        or payload != proof
    ):
        deny("STANDING_REVIEW_INVALID")
    return digest(proof)


def recheck_reviewer(session, task_id, app):
    """Local veto after the final installation check in the same signed lineage."""
    # _lineage already verified the signature and the reviewer's unique stable
    # key. Time-based permission changes can take effect without a new write.
    task = session.get(TaskRow, task_id)
    reviewer = session.scalar(
        select(IdentityAgentRow.id).where(IdentityAgentRow.stable_key == "local-result-reviewer")
    )
    if not reviewer or task is None or not task.parent_task_id:
        deny("STANDING_REVIEW_REQUIRED")
    app.state.result_review_service.authorize(
        reviewer, task.parent_task_id, review=True, session=session
    )


def original_owner(session, task_id, *, live=None):
    """Bind the sole native and leased attempts, even after a paused handoff."""
    task = session.get(TaskRow, task_id)
    runs = session.scalars(
        select(AgentRuntimeRunRow).where(AgentRuntimeRunRow.task_id == task_id).limit(2)
    ).all()
    attempts = session.scalars(
        select(TaskAttemptRow).where(TaskAttemptRow.task_id == task_id).limit(2)
    ).all()
    if task is None or task.retry_count or len(runs) != 1 or len(attempts) != 1:
        deny("STANDING_OWNER_REQUIRED")
    run, attempt = runs[0], attempts[0]
    native = session.scalars(
        select(AgentRuntimeAttemptRow).where(AgentRuntimeAttemptRow.run_id == run.run_id).limit(2)
    ).all()
    if (
        attempt.attempt_number != 1
        or run.attempt_count != 1
        or len(native) != 1
        or native[0].attempt_number != 1
    ):
        deny("STANDING_OWNER_REQUIRED")
    if live is not None:
        lease = session.get(TaskLeaseRow, task_id)
        if (
            live.run_id != run.run_id
            or live.active_attempt_id != native[0].attempt_id
            or live.state != "running"
            or attempt.ended_at is not None
            or attempt.outcome is not None
            or lease is None
            or lease.attempt_number != 1
            or lease.worker_id != attempt.worker_id
            or lease.lease_token != attempt.lease_token
        ):
            deny("STANDING_OWNER_REQUIRED")
    return digest(
        [run.run_id, native[0].attempt_id, attempt.id, attempt.worker_id, attempt.lease_token]
    )


def _evidence(session, task_id, scope, app):
    return digest([_lineage(session, task_id, scope, app), original_owner(session, task_id)])


def _fields(scope):
    return scope.model_dump(
        exclude={
            "sponsor_id",
            "reviewer_public_key",
            "coding_profiles",
            "remote_coding_bindings",
            "integration_scope_sha256",
            "deployment_scope_sha256",
        }
    )


def require_scope(session, approval, trust, app):
    """Reconstruct every delegated field even for an already issued policy."""
    scope = trust.standing
    policy = approval.policy
    if (
        scope is None
        or trust != app.state.operating_authorization.trust()
        or approval.approved_by != scope.sponsor_id
        or policy.additional_targets
        or policy.starts_at != approval.approved_at
        or policy.expires_at > approval.approved_at + timedelta(hours=1)
        or policy.model_dump(include=set(_fields(scope)))
        != {k: v for k, v in _fields(scope).items() if v is not None}
        or policy.standing_evidence_sha256 != _evidence(session, policy.task_id, scope, app)
    ):
        deny("STANDING_AUTHORITY_CHANGED")


def issue(authorization, actor, request):
    app = authorization.app
    workspace = app.state.self_build_workspace_service
    with authorization.leases._write() as session:
        state = authorization.system(session)
        trust = authorization.require_installation()
        scope = trust.standing
        if scope is None or actor.actor_id != scope.runtime_actor_id:
            deny("STANDING_AUTHORITY_DISABLED")
        now = datetime.now(UTC)
        run = workspace.repository.runtime(session, request.runtime_run_id)
        plan = workspace._workspace_plan(request, run)
        if (
            plan.plan_hash != request.expected_plan_hash
            or plan.repository_id != scope.repository_id
            or plan.base_sha != scope.base_sha
            or plan.base_branch != "main"
            or plan.policy_digest != scope.repository_policy_digest
            or run.agent_id != actor.actor_id
            or run.state != "running"
            or not run.active_attempt_id
        ):
            deny("STANDING_OWNER_REQUIRED")
        workspace._reservation_owner(request, plan, run, session, now)
        original_owner(session, plan.task_id, live=run)
        workspace.authorize(actor, plan.task_id, session, write=True)
        sponsor = app.state.agent_runtime_service.authorizer.authenticate(scope.sponsor_id)
        authorization.standing_sponsor(sponsor, session)
        workspace.authorize(sponsor, plan.task_id, session, write=True)
        try:
            spec = AgentRunSnapshot.model_validate_json(run.snapshot_json).specification
            current = json.loads(run.specification_json)
        except (TypeError, ValueError):
            deny("STANDING_RUN_INVALID")
        if (
            spec.model_dump(mode="json") != current
            or spec.run_id != run.run_id
            or spec.task_id != plan.task_id
            or spec.agent_id != actor.actor_id
            or spec.maximum_permitted_attempts != 1
            or spec.autonomous_execution is not None
            or spec.deadline is None
            or spec.deadline <= now
        ):
            deny("STANDING_RUN_INVALID")

        # A retry returns the original challenge. A revoked or expired decision
        # cannot be refreshed by replaying the task under a new run or lease.
        previous = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == POLICY_APPROVED,
                AuditEventRow.task_id == plan.task_id,
            )
            .limit(2)
        ).all()
        if previous:
            if (
                len(previous) != 1
                or previous[0].actor != DECISION_ISSUER
                or previous[0].event_session_id != state.event_session_id
            ):
                deny("STANDING_POLICY_CONFLICT")
            approval, _ = authorization.current(session, previous[0].id, now)
            if approval.policy.run_spec_sha256 != digest(current):
                deny("STANDING_POLICY_CONFLICT")
        else:
            policy = OperatingPolicy(
                **_fields(scope),
                standing_evidence_sha256=_evidence(session, plan.task_id, scope, app),
                task_id=plan.task_id,
                run_spec_sha256=digest(current),
                artifacts=trust.approved_artifacts,
                verifier_trust_sha256=digest(trust.model_dump(mode="json")),
                starts_at=now,
                expires_at=min(now + timedelta(hours=1), spec.deadline),
                decision_lifetime_seconds=300,
            )
            payload = {
                "policy": policy.model_dump(mode="json"),
                "policy_sha256": digest(policy.model_dump(mode="json")),
                "approved_by": scope.sponsor_id,
                "approved_at": now.isoformat(),
                "challenge": token_hex(32),
            }
            identifier = authorization.emit(
                session, POLICY_APPROVED, plan.task_id, DECISION_ISSUER, payload
            )
            approval = ApprovedOperatingPolicy(policy_id=identifier, **payload)
            require_scope(session, approval, trust, app)
        # The signed scope and installation checks can span a change in effective
        # permissions. Refuse inside this transaction, including on policy replay.
        authorization.standing_sponsor(sponsor, session)
        recheck_reviewer(session, plan.task_id, app)
        workspace.authorize(sponsor, plan.task_id, session, write=True)
        workspace.authorize(actor, plan.task_id, session, write=True)
        now = datetime.now(UTC)
        workspace._reservation_owner(request, plan, run, session, now)
        if not approval.approved_at <= now < approval.policy.expires_at:
            deny("OPERATING_POLICY_EXPIRED")
    authorization.leases.repository.refresh_event_cursor()
    return approval

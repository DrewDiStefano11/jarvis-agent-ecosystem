"""Issue bounded operating policies from protected scope and native scheduled evidence."""

import json
from datetime import UTC, datetime, timedelta
from secrets import token_hex

from sqlalchemy import select

from app.db.models import AuditEventRow
from app.models.agent_runtime import AgentRunSnapshot
from app.models.operational_authorization import ApprovedOperatingPolicy, OperatingPolicy
from app.operational_authorization import DECISION_ISSUER, POLICY_APPROVED, deny
from app.self_build.policy import digest
from app.self_improvement.backlog_repository import ImprovementBacklogRepository


def _lineage(session, task_id, scope):
    evidence = ImprovementBacklogRepository.development_evidence_in_session(session, task_id)
    if (
        evidence is None
        or evidence.reviewed_plan is None
        or evidence.reviewed_plan.development_task_id != task_id
        or evidence.entry.priority in {"critical", "high"}
        or evidence.proposal.risk == "high"
        or evidence.proposal.priority in {"critical", "high"}
        or any(item.hard_gate for item in evidence.observations)
    ):
        deny("STANDING_REVIEW_REQUIRED")
    analysis, _ = ImprovementBacklogRepository.validate_lineage(session, evidence.entry)
    if analysis.baseline.repo_sha != scope.base_sha:
        deny("STANDING_BASE_CHANGED")
    return digest(evidence.model_dump(mode="json"))


def _fields(scope):
    return scope.model_dump(
        exclude={
            "sponsor_id",
            "coding_profiles",
            "integration_scope_sha256",
            "deployment_scope_sha256",
        }
    )


def require_scope(session, approval, trust):
    """Reconstruct every delegated field even for an already issued policy."""
    scope = trust.standing
    policy = approval.policy
    if (
        scope is None
        or approval.approved_by != scope.sponsor_id
        or policy.additional_targets
        or policy.starts_at != approval.approved_at
        or policy.expires_at > approval.approved_at + timedelta(hours=1)
        or policy.model_dump(include=set(_fields(scope)))
        != {k: v for k, v in _fields(scope).items() if v is not None}
        or policy.standing_evidence_sha256 != _lineage(session, policy.task_id, scope)
    ):
        deny("STANDING_AUTHORITY_CHANGED")


def issue(authorization, actor, request):
    app = authorization.app
    workspace = app.state.self_build_workspace_service
    with authorization.leases._write() as session:
        state = authorization.system(session)
        trust = authorization.trust()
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
        workspace.authorize(actor, plan.task_id, session, write=True)
        sponsor = app.state.agent_runtime_service.authorizer.authenticate(scope.sponsor_id)
        authorization.operator(sponsor, session)
        workspace.authorize(sponsor, plan.task_id, session, write=True)
        lineage = _lineage(session, plan.task_id, scope)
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
                AuditEventRow.actor == DECISION_ISSUER,
                AuditEventRow.event_session_id == state.event_session_id,
            )
            .limit(2)
        ).all()
        if previous:
            if len(previous) != 1:
                deny("STANDING_POLICY_CONFLICT")
            approval, _ = authorization.current(session, previous[0].id, now)
            if approval.policy.run_spec_sha256 != digest(current):
                deny("STANDING_POLICY_CONFLICT")
        else:
            policy = OperatingPolicy(
                **_fields(scope),
                standing_evidence_sha256=lineage,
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
            require_scope(session, approval, trust)
    authorization.leases.repository.refresh_event_cursor()
    return approval

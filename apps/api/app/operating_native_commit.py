"""Finite operating authority for the existing protected native commit journal."""

from datetime import UTC, datetime, timedelta

from app.db.models import AuditEventRow
from app.models.git_execution import NativeCommitApproval
from app.models.operational_authorization import (
    ApprovedOperatingPolicy,
    NativeCommitDecision,
    RuntimeGrantIntent,
)
from app.operating_source_validation import require_source_scope
from app.operating_sponsor import workspace_sponsor
from app.operational_authorization import DECISION_ISSUER, POLICY_APPROVED, deny, policy_issuer
from app.self_build.policy import digest

COMMIT_DECISION = "self_build.commit_execution.policy_approved"


def _scope(approval, plan):
    from app.development_agent.native_queue import original_state
    from app.development_validation.evidence import build_execution_plan

    if approval.policy.native_commit_lifetime_seconds is None:
        deny("OPERATING_NATIVE_COMMIT_DISABLED")
    require_source_scope(
        approval.policy.source_validation,
        build_execution_plan(original_state(plan), boundary="publication"),
    )


def history(session, event, row, plan, command_id):
    try:
        payload = event.payload["payload"]
        decision = NativeCommitDecision.model_validate(payload["decision"])
        origin = session.get(AuditEventRow, decision.policy_id)
        approved = ApprovedOperatingPolicy.model_validate(
            {"policy_id": origin.id, **origin.payload["payload"]}
        )
        lifetime = approved.policy.native_commit_lifetime_seconds
        if (
            event.event_type != COMMIT_DECISION
            or event.actor != DECISION_ISSUER
            or event.task_id != row.task_id
            or origin.event_type != POLICY_APPROVED
            or origin.actor != policy_issuer(approved)
            or origin.task_id != approved.policy.task_id
            or event.event_session_id != origin.event_session_id
            or event.sequence_number <= origin.sequence_number
            or decision.approved_by != approved.approved_by
            or decision.approved_by == row.actor_id
            or decision.policy_sha256 != approved.policy_sha256
            or approved.policy_sha256 != digest(approved.policy.model_dump(mode="json"))
            or row.task_id not in {target.task_id for target in approved.policy.targets()}
            or row.actor_id != approved.policy.runtime_actor_id
            or decision.workspace_id != row.id
            or decision.repository_id != row.repository_id
            or decision.repository_id != approved.policy.repository_id
            or decision.runtime_run_id != row.runtime_run_id
            or decision.base_sha != approved.policy.base_sha
            or decision.base_sha != row.plan_json["base_sha"]
            or decision.expected_plan_hash != row.plan_json["plan_hash"]
            or decision.worker_id != row.worker_id
            or decision.command_id != command_id
            or decision.native_plan_hash != plan.plan_hash
            or payload["policy_id"] != decision.policy_id
            or payload["expiresAt"] != decision.expires_at.isoformat()
            or payload["plan"] != plan.model_dump(mode="json")
            or payload["decision_sha256"]
            != digest({key: value for key, value in payload.items() if key != "decision_sha256"})
            or not approved.approved_at
            <= decision.issued_at
            < decision.expires_at
            <= approved.policy.expires_at
            or lifetime is None
            or decision.expires_at - decision.issued_at > timedelta(seconds=lifetime)
        ):
            deny("OPERATING_NATIVE_COMMIT_EVIDENCE_INVALID")
    except (AttributeError, KeyError, TypeError, ValueError):
        deny("OPERATING_NATIVE_COMMIT_EVIDENCE_INVALID")
    _scope(approved, plan)
    return decision


def _sponsor(service, session, row, decision, expires_at):
    actor = workspace_sponsor(
        service.app,
        session,
        row.id,
        decision.policy_id,
        decision.approved_by,
        expires_at=expires_at,
    )
    service.preparation.operator(actor, row, session)
    service.permission(actor, row, session)
    return actor


def require_live(service, session, event, actor, row, plan, request):
    decision = history(session, event, row, plan, request.command_id)
    now = datetime.now(UTC)
    if (
        actor.actor_id != row.actor_id
        or request.worker_id != decision.worker_id
        or not decision.issued_at <= now < decision.expires_at
    ):
        deny("OPERATING_NATIVE_COMMIT_EXPIRED_OR_FOREIGN")
    sponsor = _sponsor(service, session, row, decision, decision.expires_at)
    scope = RuntimeGrantIntent(
        policy_id=decision.policy_id,
        receipt_id=decision.receipt_id,
        repository_id=decision.repository_id,
        runtime_run_id=decision.runtime_run_id,
        base_sha=decision.base_sha,
        expected_plan_hash=decision.expected_plan_hash,
        worker_id=decision.worker_id,
        lease_token=request.lease_token,
    )
    grant = service.app.state.operating_runtime_grants.require_current_plan(
        session, actor, scope, decision.runtime_grant_plan_sha256, "git.commit"
    )
    if not decision.issued_at <= datetime.now(UTC) < decision.expires_at:
        deny("OPERATING_NATIVE_COMMIT_EXPIRED_OR_FOREIGN")
    return sponsor, min(decision.expires_at, grant.record.expires_at)


def approve(service, actor, workspace_id, request, *, standing_plan_sha256=None):
    authorization = service.app.state.operating_authorization
    grants = service.app.state.operating_runtime_grants

    def persist(plan, snapshot, program, guard, metadata):
        with service.repository.leases._write() as session:
            row, attempt, *_ = service.preparation.live(
                actor, workspace_id, session, request=request
            )
            service.permission(actor, row, session)
            if standing_plan_sha256 is None:
                grant, _ = grants.require(session, actor, request, request.grant_id, "git.commit")
            else:
                # The standing worker can renew its grant during native measurement.
                grant = grants.require_current_plan(
                    session, actor, request, standing_plan_sha256, "git.commit"
                )
            now = datetime.now(UTC)
            approved, _ = authorization.current(session, request.policy_id, now)
            _sponsor(service, session, row, approved, grant.record.expires_at)
            if (
                row.runtime_run_id != request.runtime_run_id
                or attempt != plan.preparation.plan.proposal.lineage.attempt_id
                or request.expected_native_plan_hash != plan.plan_hash
            ):
                deny("OPERATING_NATIVE_COMMIT_PLAN_CHANGED")
            _scope(approved, plan)
            if approved.policy.standing_evidence_sha256 is not None:
                from app.routine_changes import Risk, classify_proposal

                proposal = service.preparation.source_record(
                    actor, workspace_id, plan.preparation.plan.source_edit_record_id
                )
                if (
                    classify_proposal(
                        proposal.plan, approved.policy.source_validation.allowed_paths
                    )
                    == Risk.HIGH
                ):
                    deny("STANDING_SOURCE_REVIEW_REQUIRED")
            now = datetime.now(UTC)
            if not grant.record.issued_at <= now < grant.record.expires_at:
                deny("OPERATING_RUNTIME_GRANT_EXPIRED")
            expires = min(
                approved.policy.expires_at,
                now + timedelta(seconds=approved.policy.native_commit_lifetime_seconds),
            )
            decision = NativeCommitDecision(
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
                workspace_id=workspace_id,
                native_plan_hash=plan.plan_hash,
                issued_at=now,
                expires_at=expires,
            )
            previous = authorization.linked_event(
                session, approved, COMMIT_DECISION, decision_task_id=row.task_id
            )
            if previous is not None:
                original = history(session, previous, row, plan, request.command_id)
                if (
                    original
                    != decision.model_copy(
                        update={
                            "issued_at": original.issued_at,
                            "expires_at": original.expires_at,
                        }
                    )
                    or now >= original.expires_at
                ):
                    deny("OPERATING_NATIVE_COMMIT_DECISION_SPENT")
                event_id, expires = previous.id, original.expires_at
            else:
                data = dict(
                    policy_id=approved.policy_id,
                    decision=decision.model_dump(mode="json"),
                    plan=plan.model_dump(mode="json"),
                    snapshot=snapshot.model_dump(mode="json"),
                    gitMetadata=metadata.model_dump(mode="json"),
                    expiresAt=expires.isoformat(),
                )
                event_id = authorization.emit(
                    session,
                    COMMIT_DECISION,
                    row.task_id,
                    DECISION_ISSUER,
                    {**data, "decision_sha256": digest(data)},
                )
            guard(check_authority=False)
            if approved.policy.standing_evidence_sha256 is not None:
                from app.development_agent.native_queue import effect_window

                effect_window(service.app, session, actor, row, standing=True)
            service.permission(actor, row, session)
            if not now <= datetime.now(UTC) < min(expires, grant.record.expires_at):
                deny("OPERATING_NATIVE_COMMIT_EXPIRED_OR_FOREIGN")
            result = NativeCommitApproval(
                approval_id=event_id,
                approved_by=approved.approved_by,
                expires_at=expires,
                plan=plan,
            )
        service.repository.leases.repository.refresh_event_cursor()
        return result

    return service.measured(actor, workspace_id, request, persist, request=request)

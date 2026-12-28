"""Short-lived runtime authority usable only with an exact native lease and plan."""

from contextlib import ExitStack
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.agent_runtime.authorization import RuntimeAuthorizationContext
from app.agent_runtime.repository import RuntimeExecutionFence
from app.db.models import AuditEventRow
from app.db.session import sqlite_writer_busy
from app.models.agent_runtime import AgentRunSnapshot
from app.models.identity import AuthorizationDecision
from app.models.operational_authorization import (
    RuntimeGrant,
    RuntimeGrantPlan,
    RuntimeGrantPreview,
    RuntimeGrantRecord,
)
from app.operating_cancellation import guard_commit
from app.operational_authorization import DECISION_ISSUER, deny
from app.self_build.policy import digest

GRANT_EVENT = "operating_policy.runtime_grant"


def _utc(value):
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


class OperatingRuntimeGrants:
    def __init__(self, app):
        self.app = app
        self.authorization = app.state.operating_authorization
        self.workspace = app.state.self_build_workspace_service
        self.leases = app.state.task_leases

    def _plan(self, session, actor, request, now):
        run = self.workspace.repository.runtime(session, request.runtime_run_id)
        if (
            run.agent_id != actor.actor_id
            or run.state != "running"
            or run.active_attempt_id is None
        ):
            deny("OPERATING_RUNTIME_OWNER_REQUIRED")
        if run.deadline is not None and _utc(run.deadline) <= now:
            deny("OPERATING_RUNTIME_DEADLINE_PASSED")
        workspace_plan = self.workspace._workspace_plan(request, run)
        if workspace_plan.plan_hash != request.expected_plan_hash:
            deny("OPERATING_RUNTIME_WORKSPACE_PLAN_CHANGED")
        lease = self.workspace._reservation_owner(request, workspace_plan, run, session, now)
        approval, eligibility = self.authorization.evaluate_reservation(
            session, actor, request, workspace_plan, run, now
        )
        if not eligibility.eligible:
            deny(eligibility.reason_code)
        limits = approval.policy.runtime_grants
        if limits is None:
            deny("OPERATING_RUNTIME_GRANTS_DISABLED")

        # This alternative requires the worker's live identity and preserves
        # explicit RBAC denials. An absent ordinary grant is the only fallback.
        identity = self.app.state.identity_service
        for key in ("runtime.read", "runtime.execute"):
            result = identity.check_permission_resource_access(
                actor.actor_id, key, "task", run.task_id, session=session
            )
            if result.matched_denials or (
                not result.allowed and result.reason_code != "no_applicable_grant"
            ):
                deny("OPERATING_RUNTIME_PERMISSION_DENIED")
        plan = RuntimeGrantPlan(
            policy_id=approval.policy_id,
            policy_sha256=approval.policy_sha256,
            approved_by=approval.approved_by,
            receipt_id=request.receipt_id,
            workspace_plan_sha256=workspace_plan.plan_hash,
            task_id=run.task_id,
            run_id=run.run_id,
            runtime_actor_id=actor.actor_id,
            native_attempt_id=run.active_attempt_id,
            worker_id=lease.worker_id,
            lease_attempt=lease.attempt_number,
            lease_sha256=digest(lease.lease_token),
            uses=(
                "runtime.read",
                "runtime.heartbeat",
                "workspace.reserve",
                *(("workspace.develop",) if approval.policy.standing_evidence_sha256 else ()),
                *(("source.validate",) if approval.policy.source_validation is not None else ()),
                *(
                    ("git.commit",)
                    if approval.policy.native_commit_lifetime_seconds is not None
                    else ()
                ),
                *(("github.draft",) if approval.policy.draft_publication is not None else ()),
            ),
            lifetime_seconds=limits.lifetime_seconds,
            maximum_renewals=limits.maximum_renewals,
        )
        deadline = min(
            approval.policy.expires_at,
            _utc(lease.expires_at),
            _utc(run.deadline) if run.deadline is not None else approval.policy.expires_at,
        )
        return plan, deadline, run, approval

    def preview(self, actor, request):
        with self.leases.session_factory() as session:
            plan, _, _, _ = self._plan(session, actor, request, datetime.now(UTC))
            return RuntimeGrantPreview(plan=plan, plan_sha256=digest(plan.model_dump(mode="json")))

    def _latest(self, session, plan):
        epoch = self.authorization.system(session).event_session_id
        rows = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == GRANT_EVENT,
                AuditEventRow.task_id == plan.task_id,
                AuditEventRow.event_session_id == epoch,
                AuditEventRow.payload["payload"]["policy_id"].as_string() == plan.policy_id,
            )
            .order_by(AuditEventRow.sequence_number)
            .limit(plan.maximum_renewals + 2)
        ).all()
        if len(rows) > plan.maximum_renewals + 1:
            deny("OPERATING_RUNTIME_GRANT_HISTORY_INVALID")

        latest = None
        for index, row in enumerate(rows):
            try:
                payload = row.payload["payload"]
                record = RuntimeGrantRecord.model_validate(payload["record"])
                valid = (
                    row.actor == DECISION_ISSUER
                    and record.plan == plan
                    and record.plan_sha256 == digest(plan.model_dump(mode="json"))
                    and payload["record_sha256"] == digest(record.model_dump(mode="json"))
                    and record.renewal_number == index
                    and record.previous_grant_id == (latest.grant_id if latest else None)
                    and timedelta(0)
                    < record.expires_at - record.issued_at
                    <= timedelta(seconds=plan.lifetime_seconds)
                    and (
                        latest is None
                        or latest.record.issued_at <= record.issued_at < latest.record.expires_at
                        and record.expires_at > latest.record.expires_at
                    )
                )
            except (KeyError, TypeError, ValueError):
                valid = False
            if not valid:
                deny("OPERATING_RUNTIME_GRANT_HISTORY_INVALID")
            latest = RuntimeGrant(grant_id=row.id, record=record)
        return latest

    def issue(self, actor, request, *, retry_begin=None):
        with ExitStack() as stack:
            # Only a failed acquisition is repeatable. Once entered, even a
            # nested BEGIN error or an uncertain commit must escape unchanged.
            while True:
                try:
                    session = stack.enter_context(self.leases._write())
                    break
                except OperationalError as error:
                    if (
                        retry_begin is None
                        or error.statement != "BEGIN IMMEDIATE"
                        or not sqlite_writer_busy(error)
                        or not retry_begin()
                    ):
                        raise
            guard_commit(session)
            now = datetime.now(UTC)
            plan, deadline, _, _ = self._plan(session, actor, request, now)
            plan_sha = digest(plan.model_dump(mode="json"))
            if plan_sha != request.expected_grant_plan_sha256:
                deny("OPERATING_RUNTIME_GRANT_PLAN_CHANGED")
            latest = self._latest(session, plan)
            # Installation verification can block. Never renew from a pre-guard clock.
            now = max(now, datetime.now(UTC))
            if latest is not None:
                self._require_live(latest, now, deadline)
                if latest.record.previous_grant_id == request.previous_grant_id:
                    return latest
                if latest.grant_id != request.previous_grant_id:
                    deny("OPERATING_RUNTIME_GRANT_SUPERSEDED")
                if latest.record.renewal_number >= plan.maximum_renewals:
                    deny("OPERATING_RUNTIME_RENEWALS_EXHAUSTED")
            elif request.previous_grant_id is not None:
                deny("OPERATING_RUNTIME_GRANT_UNKNOWN")

            expires = min(now + timedelta(seconds=plan.lifetime_seconds), deadline)
            if expires <= now or latest is not None and expires <= latest.record.expires_at:
                deny("OPERATING_RUNTIME_GRANT_CANNOT_EXTEND")
            record = RuntimeGrantRecord(
                plan=plan,
                plan_sha256=plan_sha,
                previous_grant_id=request.previous_grant_id,
                renewal_number=latest.record.renewal_number + 1 if latest else 0,
                issued_at=now,
                expires_at=expires,
            )
            data = record.model_dump(mode="json")
            grant_id = self.authorization.emit(
                session,
                GRANT_EVENT,
                plan.task_id,
                DECISION_ISSUER,
                {"policy_id": plan.policy_id, "record": data, "record_sha256": digest(data)},
            )
        self.leases.repository.refresh_event_cursor()
        return RuntimeGrant(grant_id=grant_id, record=record)

    @staticmethod
    def _require_live(grant, now, deadline):
        if not grant.record.issued_at <= now < grant.record.expires_at <= deadline:
            deny("OPERATING_RUNTIME_GRANT_EXPIRED")

    def require(self, session, actor, request, grant_id, use):
        now = datetime.now(UTC)
        plan, deadline, run, _ = self._plan(session, actor, request, now)
        grant = self._latest(session, plan)
        if grant is None or grant.grant_id != grant_id or use not in plan.uses:
            deny("OPERATING_RUNTIME_GRANT_REQUIRED")
        self._require_live(grant, max(now, datetime.now(UTC)), deadline)
        return grant, run

    def require_current_plan(self, session, actor, request, plan_sha256, use):
        """Resolve a renewal by immutable original grant plan, only inside a native gate."""
        grant, _ = self.require_current_authority(session, actor, request, plan_sha256, use)
        return grant

    def require_current_authority(self, session, actor, request, plan_sha256, use):
        """Return this check's authenticated policy together with its matching live grant."""
        now = datetime.now(UTC)
        plan, deadline, _, approval = self._plan(session, actor, request, now)
        grant = self._latest(session, plan)
        if grant is None or grant.record.plan_sha256 != plan_sha256 or use not in plan.uses:
            deny("OPERATING_RUNTIME_GRANT_REQUIRED")
        self._require_live(grant, max(now, datetime.now(UTC)), deadline)
        return grant, approval

    def read_run(self, actor, request):
        with self.leases.session_factory() as session:
            _, run = self.require(session, actor, request, request.grant_id, "runtime.read")
            return AgentRunSnapshot.model_validate_json(run.snapshot_json)

    def heartbeat(self, actor, request, command):
        if command.run_id != request.runtime_run_id:
            deny("OPERATING_RUNTIME_COMMAND_SCOPE")

        def check(session):
            grant, run = self.require(
                session, actor, request, request.grant_id, "runtime.heartbeat"
            )
            if command.attempt_id != run.active_attempt_id:
                deny("OPERATING_RUNTIME_COMMAND_SCOPE")
            return grant

        with self.leases.session_factory() as session:
            grant = check(session)
        task_id = grant.record.plan.task_id
        context = RuntimeAuthorizationContext(
            actor=actor,
            permission_key="runtime.execute",
            resource_type="task",
            resource_id=task_id,
            allowed_by_admin=False,
            decision=AuthorizationDecision(
                allowed=True,
                permission_key="runtime.execute",
                actor_agent_id=actor.actor_id,
                resource_type="task",
                resource_id=task_id,
                matched_grants=[grant.grant_id],
                matched_denials=[],
                decisive_rule="operating_runtime_grant",
                reason_code="exact_lease_bound_heartbeat",
            ),
        )
        return self.app.state.agent_runtime_service.handle_leased_policy_heartbeat(
            command,
            actor,
            context,
            execution_fence=RuntimeExecutionFence(task_id, request.worker_id, request.lease_token),
            commit_guard=check,
        )

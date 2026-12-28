"""Finite policy decisions consumed by the existing protected validation journal."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.event import listen

from app.db.models import AuditEventRow
from app.models.operational_authorization import (
    ApprovedOperatingPolicy,
    RuntimeGrantIntent,
    SourceValidationBinding,
)
from app.models.validation_journal import JournalApproval, JournalRequest
from app.operating_sponsor import workspace_sponsor
from app.operational_authorization import DECISION_ISSUER, POLICY_APPROVED, deny, policy_issuer
from app.self_build.policy import digest

SOURCE_DECISION = "development_validation.policy_approved"


def require_source_scope(scope, plan):
    if (
        scope is None
        or plan.validation.policy_digest != scope.validation_policy_sha256
        or plan.validation.blocked_paths
        or not plan.code_state.changes
        or not {gate.gate for gate in plan.validation.gates}.issubset(scope.allowed_gates)
        or any(
            change.path not in scope.allowed_paths
            or change.before_mode != "100644"
            or change.after_mode != "100644"
            for change in plan.code_state.changes
        )
    ):
        deny("OPERATING_SOURCE_VALIDATION_SCOPE_DENIED")


class OperatingSourceValidation:
    def __init__(self, journal):
        self.journal = journal
        self.app = journal.app
        self.authorization = self.app.state.operating_authorization
        self.runtime_grants = self.app.state.operating_runtime_grants

    def _operator(self, approval, workspace_id, session):
        operator = workspace_sponsor(
            self.app,
            session,
            workspace_id,
            approval.policy_id,
            approval.approved_by,
            expires_at=approval.policy.expires_at,
        )
        self.journal._operator(operator, workspace_id, session)

    def approve(self, actor, workspace_id, request, *, dispatch_id=None):
        return self._decide(actor, workspace_id, request, dispatch_id, prepare=False)

    def approve_and_prepare(self, actor, workspace_id, request, *, dispatch_id):
        """Worker only. Preserve the pinned source through the independent journal fences."""
        from app.development_agent.native_validation import QueuedCommitStateReader

        reader = self.journal.state_reader
        if (
            type(reader) is not QueuedCommitStateReader
            or reader.app is not self.app
            or reader.controller_guard is not None
            or not dispatch_id
        ):
            deny("OPERATING_SOURCE_VALIDATION_OWNER_CHANGED")
        return self._decide(actor, workspace_id, request, dispatch_id, prepare=True)

    def _decide(self, actor, workspace_id, request, dispatch_id, *, prepare):
        def decide(original):
            approval = self._approve(actor, workspace_id, request, dispatch_id, original)
            if not prepare:
                return approval
            return self.journal.prepare(
                actor,
                workspace_id,
                JournalRequest(
                    expected_plan_hash=request.expected_execution_plan_hash,
                    approval_id=approval.approval_id,
                    worker_id=request.worker_id,
                    lease_token=request.lease_token,
                ),
            )

        hold = getattr(self.journal.state_reader, "with_pins", None)
        if callable(hold):
            with self.journal.repository.sessions() as session:
                row, _ = self.journal._context(actor, workspace_id, session, write=True)
                grant, _ = self.runtime_grants.require(
                    session, actor, request, request.grant_id, "source.validate"
                )
                if row.actor_id != actor.actor_id or row.runtime_run_id != request.runtime_run_id:
                    deny("OPERATING_SOURCE_VALIDATION_OWNER_CHANGED")
                return hold(
                    row,
                    session,
                    request.queue_id,
                    lambda: decide(grant.record.plan_sha256),
                )
        if prepare:
            deny("OPERATING_SOURCE_VALIDATION_OWNER_CHANGED")
        return decide(None)

    def _approve(self, actor, workspace_id, request, dispatch_id, original):
        leases = self.journal.repository.leases
        with leases._write() as session:
            now = datetime.now(UTC)
            row, run = self.journal._context(actor, workspace_id, session, write=True)
            if original is None:
                grant, _ = self.runtime_grants.require(
                    session, actor, request, request.grant_id, "source.validate"
                )
            else:
                # A renewal during the scan must still refer to the identical plan.
                grant = self.runtime_grants.require_current_plan(
                    session, actor, request, original, "source.validate"
                )
            approval, _ = self.authorization.current(session, request.policy_id, now)
            self._operator(approval, workspace_id, session)
            if (
                row.actor_id != actor.actor_id
                or run.run_id != request.runtime_run_id
                or row.worker_id != request.worker_id
                or row.lease_fingerprint != digest(request.lease_token)
            ):
                deny("OPERATING_SOURCE_VALIDATION_OWNER_CHANGED")
            _, _, plan = self.journal._plan(
                actor,
                workspace_id,
                session,
                queue_id=request.queue_id,
                dispatch_id=dispatch_id,
                committed_head=request.committed_head,
            )
            if plan.execution_plan_hash != request.expected_execution_plan_hash:
                deny("OPERATING_SOURCE_VALIDATION_PLAN_CHANGED")
            scope = approval.policy.source_validation
            require_source_scope(scope, plan)
            binding = SourceValidationBinding(
                policy_id=approval.policy_id,
                policy_sha256=approval.policy_sha256,
                approved_by=approval.approved_by,
                receipt_id=request.receipt_id,
                workspace_id=workspace_id,
                repository_id=request.repository_id,
                runtime_run_id=run.run_id,
                base_sha=request.base_sha,
                expected_plan_hash=request.expected_plan_hash,
                worker_id=request.worker_id,
                runtime_grant_plan_sha256=grant.record.plan_sha256,
                execution_plan_hash=plan.execution_plan_hash,
                queue_id=request.queue_id,
                committed_head=request.committed_head,
            )
            records = session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.event_type == SOURCE_DECISION,
                    AuditEventRow.task_id == row.task_id,
                    AuditEventRow.payload["payload"]["policy_id"].as_string() == approval.policy_id,
                    func.coalesce(
                        AuditEventRow.payload["payload"]["binding"]["committed_head"].as_boolean(),
                        False,
                    )
                    == request.committed_head,
                )
                .limit(2)
            ).all()
            if len(records) > 1:
                deny("OPERATING_SOURCE_VALIDATION_PROVENANCE_INVALID")
            prior = records[0] if records else None
            current = self.runtime_grants.require_current_plan(
                session, actor, request, binding.runtime_grant_plan_sha256, "source.validate"
            )
            self.journal.workspace.authorize(actor, row.task_id, session, write=True)
            if prior is not None:
                recorded, expires = self.history(session, prior, row, plan)
                if recorded != binding or datetime.now(UTC) >= expires:
                    deny("OPERATING_SOURCE_VALIDATION_DECISION_SPENT")
                decision_id = prior.id
            else:
                # Source authority is finite. A renewed runtime grant can sustain
                # the same decision, but cannot extend its own source deadline.
                issued = datetime.now(UTC)
                expires = min(
                    approval.policy.expires_at, issued + timedelta(seconds=scope.lifetime_seconds)
                )
                data = {
                    "policy_id": approval.policy_id,
                    "workspaceId": workspace_id,
                    "plan": plan.model_dump(mode="json"),
                    "issuedAt": issued.isoformat(),
                    "expiresAt": expires.isoformat(),
                    "binding": binding.model_dump(mode="json"),
                }
                decision_id = self.authorization.emit(
                    session,
                    SOURCE_DECISION,
                    row.task_id,
                    DECISION_ISSUER,
                    {**data, "decision_sha256": digest(data)},
                )
            self.require_progress(session, actor, row, request, current, expires)
            result = JournalApproval(
                approval_id=decision_id,
                workspace_id=workspace_id,
                plan=plan,
                approved_by=approval.approved_by,
                expires_at=expires,
            )
        leases.repository.refresh_event_cursor()
        return result

    def require_progress(self, session, actor, row, request, grant, expiry):
        """A forward effect can only shorten the original admission and native grant."""
        from app.development_agent.native_queue import effect_window

        check = effect_window(
            self.app, session, actor, row, standing="workspace.develop" in grant.record.plan.uses
        )

        def live(transaction):
            self.journal.workspace.authorize(actor, row.task_id, transaction, write=True)
            self.journal.repository.leases._require_lease(
                transaction, row.task_id, request.worker_id, request.lease_token, datetime.now(UTC)
            )
            end = check()
            deadline = min(expiry, grant.record.expires_at)
            if not grant.record.issued_at <= datetime.now(UTC) < deadline:
                deny("OPERATING_SOURCE_VALIDATION_PLAN_CHANGED")
            return deadline if end is None else min(deadline, end)

        def veto(transaction):
            transaction.flush()
            live(transaction)

        listen(session, "before_commit", veto, once=True)
        return live(session)

    @staticmethod
    def history(session, event, row, plan):
        """Retained provenance can be read after expiry or revocation. It grants nothing."""
        try:
            data = event.payload["payload"]
            binding = SourceValidationBinding.model_validate(data["binding"])
            issuer = session.get(AuditEventRow, binding.policy_id)
            approval = ApprovedOperatingPolicy.model_validate(
                {"policy_id": issuer.id, **issuer.payload["payload"]}
            )
            expires = datetime.fromisoformat(data["expiresAt"])
            issued = datetime.fromisoformat(data["issuedAt"])
            scope = approval.policy.source_validation
            if (
                event.event_type != SOURCE_DECISION
                or event.actor != DECISION_ISSUER
                or event.task_id != row.task_id
                or issuer.event_type != POLICY_APPROVED
                or issuer.actor != policy_issuer(approval)
                or issuer.task_id != approval.policy.task_id
                or issuer.event_session_id != event.event_session_id
                or issuer.sequence_number >= event.sequence_number
                or data["policy_id"] != binding.policy_id
                or approval.policy_id != binding.policy_id
                or binding.approved_by != approval.approved_by
                or binding.approved_by == row.actor_id
                or binding.policy_sha256 != approval.policy_sha256
                or approval.policy_sha256 != digest(approval.policy.model_dump(mode="json"))
                or row.task_id not in {target.task_id for target in approval.policy.targets()}
                or approval.policy.runtime_actor_id != row.actor_id
                or binding.workspace_id != row.id
                or data["workspaceId"] != row.id
                or binding.repository_id != row.repository_id
                or binding.repository_id != approval.policy.repository_id
                or binding.base_sha != row.plan_json["base_sha"]
                or binding.base_sha != approval.policy.base_sha
                or binding.worker_id != row.worker_id
                or binding.runtime_run_id != row.runtime_run_id
                or binding.expected_plan_hash != row.plan_json["plan_hash"]
                or binding.execution_plan_hash != plan.execution_plan_hash
                or data["plan"] != plan.model_dump(mode="json")
                or data["decision_sha256"]
                != digest({key: value for key, value in data.items() if key != "decision_sha256"})
                or not approval.approved_at <= issued < expires <= approval.policy.expires_at
                or scope is None
                or expires - issued > timedelta(seconds=scope.lifetime_seconds)
            ):
                deny("OPERATING_SOURCE_VALIDATION_PROVENANCE_INVALID")
        except (AttributeError, KeyError, TypeError, ValueError):
            deny("OPERATING_SOURCE_VALIDATION_PROVENANCE_INVALID")
        require_source_scope(scope, plan)
        return binding, expires

    def require_live(
        self, session, actor, request, event, row, *, expected_plan=None, finalize=None
    ):
        try:
            queued = SourceValidationBinding.model_validate(event.payload["payload"]["binding"])
        except (AttributeError, KeyError, TypeError, ValueError):
            deny("OPERATING_SOURCE_VALIDATION_PROVENANCE_INVALID")
        if finalize is not None:
            if expected_plan is None or not queued.committed_head:
                deny("OPERATING_SOURCE_VALIDATION_PLAN_CHANGED")

            def pinned(plan, guard):
                _, grant = self._require_plan(
                    session, actor, request, event, row, plan, expected_plan
                )
                return finalize(grant, guard)

            return self.journal._plan(
                actor,
                row.id,
                session,
                queue_id=queued.queue_id,
                committed_head=True,
                finalize=pinned,
            )
        _, _, plan = self.journal._plan(
            actor, row.id, session, queue_id=queued.queue_id, committed_head=queued.committed_head
        )
        return self._require_plan(session, actor, request, event, row, plan, expected_plan)

    def _require_plan(self, session, actor, request, event, row, plan, expected_plan):
        binding, expiry = self.history(session, event, row, plan)
        now = datetime.now(UTC)
        if (
            expiry <= now
            or datetime.fromisoformat(event.payload["payload"]["issuedAt"]) > now
            or actor.actor_id != row.actor_id
            or request.expected_plan_hash != binding.execution_plan_hash
            or (expected_plan is not None and expected_plan != plan)
        ):
            deny("OPERATING_SOURCE_VALIDATION_PLAN_CHANGED")
        approval, _ = self.authorization.current(session, binding.policy_id, now)
        self._operator(approval, row.id, session)
        grant = self.runtime_grants.require_current_plan(
            session,
            actor,
            RuntimeGrantIntent(
                **binding.model_dump(
                    exclude={
                        "policy_sha256",
                        "approved_by",
                        "workspace_id",
                        "runtime_grant_plan_sha256",
                        "execution_plan_hash",
                        "queue_id",
                        "committed_head",
                    }
                ),
                lease_token=request.lease_token,
            ),
            binding.runtime_grant_plan_sha256,
            "source.validate",
        )
        self.journal.workspace.authorize(actor, row.task_id, session, write=True)
        if (
            not datetime.fromisoformat(event.payload["payload"]["issuedAt"])
            <= datetime.now(UTC)
            < expiry
        ):
            deny("OPERATING_SOURCE_VALIDATION_PLAN_CHANGED")
        return plan, grant

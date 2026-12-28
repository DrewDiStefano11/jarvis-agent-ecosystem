"""Exact decisions consumed through the existing native journals, never model authority."""

import asyncio
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from threading import Event
from time import monotonic, sleep

from sqlalchemy import select
from sqlalchemy.exc import OperationalError

from app.agent_runtime.authorization import RuntimeActorContext
from app.db.models import AuditEventRow, TaskLeaseRow
from app.db.session import sqlite_writer_busy
from app.models.git_inspection import InspectRepositoryRequest
from app.models.operational_authorization import RuntimeGrantIntent, RuntimeGrantRequest
from app.models.workspace_creation import CreateWorkspaceRequest
from app.operating_sponsor import limit_sponsor, workspace_sponsor
from app.operational_authorization import DECISION_ISSUER, WORKSPACE_DECISION, deny
from app.routine_changes import Risk, classify_proposal
from app.self_build.policy import digest

INSPECT = "self_build.git_inspection.approved"
CREATE = "self_build.workspace_creation.approved"


_grant_stops = ContextVar("grant_monitor_stops", default=())


def monitor_cancelled():
    return any(stop.is_set() for stop in _grant_stops.get())


class GrantMonitor:
    """Renew the same finite grant while an eligible native operation is running."""

    def __init__(self, app, actor, use):
        self.service = app.state.operating_runtime_grants
        self.actor = actor
        self.current = use
        with self.service.leases.session_factory() as session:
            self.grant, _ = self.service.require(
                session, actor, use, use.grant_id, "workspace.develop"
            )

    def remaining(self):
        return (self.grant.record.expires_at - datetime.now(UTC)).total_seconds()

    @property
    def worker_id(self):
        return self.current.worker_id

    @property
    def lease_token(self):
        return self.current.lease_token

    def renewal_delay(self):
        record = self.grant.record
        # Runtime issuance is clipped to the task lease and run deadlines.
        # Using the configured maximum here can spend every renewal immediately.
        return self.remaining() - (record.expires_at - record.issued_at).total_seconds() / 3

    def renew(self):
        record = self.grant.record
        if record.renewal_number >= record.plan.maximum_renewals:
            deny("OPERATING_RUNTIME_RENEWALS_EXHAUSTED")

        entered = False

        def live(session):
            nonlocal entered
            entered = True
            self.service.require(
                session, self.actor, self.current, self.current.grant_id, "workspace.develop"
            )

        # A protected validation read can hold SQLite's writer while inspecting
        # native Git state. Only retry failure to BEGIN, never an uncertain write.
        deadline = monotonic() + min(90, self.remaining())
        for attempt in range(20):
            try:
                self.service.leases.renew_lease(
                    record.plan.task_id, self.worker_id, self.lease_token, commit_guard=live
                )
                break
            except OperationalError as error:
                if (
                    entered
                    or error.statement != "BEGIN IMMEDIATE"
                    or not sqlite_writer_busy(error)
                    or attempt == 19
                    or min(deadline - monotonic(), self.remaining()) <= 0.25
                ):
                    raise
                sleep(0.25)
        self.grant = self.service.issue(
            self.actor,
            RuntimeGrantRequest(
                **self.current.model_dump(exclude={"grant_id"}),
                previous_grant_id=self.current.grant_id,
                expected_grant_plan_sha256=self.grant.record.plan_sha256,
            ),
        )
        self.current = self.current.model_copy(update={"grant_id": self.grant.grant_id})

    async def run(self, operation, *args):
        stop = Event()
        token = _grant_stops.set((*_grant_stops.get(), stop))
        try:
            work = asyncio.create_task(asyncio.to_thread(operation, *args))
        finally:
            _grant_stops.reset(token)
        try:
            while not work.done():
                delay = self.renewal_delay()
                if delay > 0:
                    await asyncio.wait({work}, timeout=delay)
                elif self.grant.record.renewal_number < self.grant.record.plan.maximum_renewals:
                    await asyncio.to_thread(self.renew)
                else:
                    # Existing fences will refuse work beyond the final deadline.
                    break
            return await asyncio.shield(work)
        finally:
            # Native calls are not cancellable by dropping a coroutine.
            if not work.done():
                stop.set()
                await asyncio.shield(asyncio.gather(work, return_exceptions=True))


def _bound(app, session, actor, row, use, *, original=None):
    if isinstance(use, GrantMonitor):
        original = use.grant.record.plan_sha256
        use = use.current
    grants = app.state.operating_runtime_grants
    authorization = app.state.operating_authorization
    if original is None:
        grant, _ = grants.require(session, actor, use, use.grant_id, "workspace.develop")
        approval, trust = authorization.current(
            session, grant.record.plan.policy_id, datetime.now(UTC)
        )
    else:
        # evaluate_reservation just reconstructed the signed review for this
        # exact call. Never retain a policy or proof between native fences.
        grant, approval = grants.require_current_authority(
            session, actor, use, original, "workspace.develop"
        )
        trust = authorization.require_installation()
        if approval.policy.verifier_trust_sha256 != digest(trust.model_dump(mode="json")):
            deny("STANDING_AUTHORITY_CHANGED")
        operator = app.state.agent_runtime_service.authorizer.authenticate(approval.approved_by)
        authorization.standing_sponsor(operator, session)
        app.state.self_build_workspace_service.authorize(
            operator, approval.policy.task_id, session, write=True
        )
    plan = grant.record.plan
    reservation = app.state.self_build_workspace_service.repository.contract(row)
    origin = session.get(AuditEventRow, row.approval_id)
    if (
        trust.standing is None
        or approval.policy.standing_evidence_sha256 is None
        or row.state != "reserved"
        or row.task_id != plan.task_id
        or row.actor_id != actor.actor_id
        or row.runtime_run_id != plan.run_id
        or row.worker_id != use.worker_id
        or row.lease_fingerprint != plan.lease_sha256
        or reservation.plan.plan_hash != plan.workspace_plan_sha256
        or origin is None
        or origin.actor != DECISION_ISSUER
        or origin.event_type != WORKSPACE_DECISION
        or origin.event_session_id != authorization.system(session).event_session_id
        or origin.task_id != row.task_id
    ):
        deny("STANDING_WORKSPACE_CONFLICT")
    expected = {
        "policy_id": plan.policy_id,
        "policy_sha256": plan.policy_sha256,
        "approved_by": plan.approved_by,
        "receipt_id": plan.receipt_id,
        "operation": "workspace.reserve",
        "plan_hash": plan.workspace_plan_sha256,
        "run_id": plan.run_id,
        "attempt_id": plan.native_attempt_id,
        "lease_attempt_number": plan.lease_attempt,
        "runtime_actor_id": plan.runtime_actor_id,
        "worker_id": plan.worker_id,
        "lease_sha256": plan.lease_sha256,
    }
    data = origin.payload.get("payload", {})
    if any(data.get(k) != v for k, v in expected.items()) or data.get("decision_sha256") != digest(
        {k: v for k, v in data.items() if k != "decision_sha256"}
    ):
        deny("STANDING_WORKSPACE_CONFLICT")
    if not grant.record.issued_at <= datetime.now(UTC) < grant.record.expires_at:
        deny("OPERATING_RUNTIME_GRANT_EXPIRED")
    sponsor = workspace_sponsor(
        app,
        session,
        row.id,
        approval.policy_id,
        plan.approved_by,
        expires_at=grant.record.expires_at,
    )
    return grant, approval, sponsor, trust.standing


def _binding(row, grant):
    return {
        "workspace_id": row.id,
        "reservation_id": row.approval_id,
        "policy_id": grant.record.plan.policy_id,
        "receipt_id": grant.record.plan.receipt_id,
        "grant_plan_sha256": grant.record.plan_sha256,
    }


def decision_sponsor(app, session, actor, row, event):
    """Preserve the legacy path. Re-evaluate delegated provenance at every native fence."""
    payload = event.payload["payload"]
    if event.actor != DECISION_ISSUER:
        if "standing" in payload:
            deny("STANDING_DECISION_INVALID")
        return RuntimeActorContext(actor_id=event.actor, stable_key="persisted-operator")
    try:
        binding = payload["standing"]
        lease = session.get(TaskLeaseRow, row.task_id)
        use = RuntimeGrantIntent(
            repository_id=row.repository_id,
            runtime_run_id=row.runtime_run_id,
            base_sha=row.plan_json["base_sha"],
            expected_plan_hash=row.plan_json["plan_hash"],
            policy_id=binding["policy_id"],
            receipt_id=binding["receipt_id"],
            worker_id=row.worker_id,
            lease_token=lease.lease_token,
        )
        grant, approval, sponsor, scope = _bound(
            app, session, actor, row, use, original=binding["grant_plan_sha256"]
        )
        issued = datetime.fromisoformat(payload["issuedAt"])
        expires = datetime.fromisoformat(payload["expiresAt"])
        if (
            event.event_session_id
            != app.state.operating_authorization.system(session).event_session_id
            or binding != _binding(row, grant)
            or payload["decision_sha256"]
            != digest({k: v for k, v in payload.items() if k != "decision_sha256"})
            or not approval.approved_at
            <= issued
            <= datetime.now(UTC)
            < expires
            <= approval.policy.expires_at
            or expires - issued > timedelta(seconds=scope.source_validation.lifetime_seconds)
        ):
            deny("STANDING_DECISION_INVALID")
    except (AttributeError, TypeError, KeyError, ValueError):
        deny("STANDING_DECISION_INVALID")
    return limit_sponsor(sponsor, expires)


def _limits(scope, selection, limits):
    local = (
        limits.provider == "ollama"
        and limits.local_endpoint
        and limits.hosted_route_digest is None
        and limits.coding_qualification_sha256 is None
        and limits.coding_profile_sha256 in scope.coding_profiles
    )
    remote = (
        limits.hosted_route_digest is not None
        and limits.local_endpoint is None
        and limits.coding_profile_sha256 is None
        and limits.coding_qualification_sha256 in scope.remote_coding_bindings
    )
    if (
        not (local or remote)
        or limits.allow_delete
        or not limits.queued_for_worker
        or limits.maximum_dispatches > 2
        or limits.maximum_reserved_output_tokens > 8192
        or limits.output_tokens_per_dispatch > 4096
        or limits.maximum_seconds > 600
        or not set(selection.paths).issubset(scope.source_validation.allowed_paths)
    ):
        deny("STANDING_DEVELOPMENT_LIMITS")


def admission_sponsor(app, session, actor, row, authority, plan, *, use=None):
    event = session.get(AuditEventRow, authority.approval_id)
    if event is None or event.actor != DECISION_ISSUER or event.event_type != CREATE:
        deny("STANDING_CREATION_REQUIRED")
    sponsor = decision_sponsor(app, session, actor, row, event)
    data = event.payload["payload"]["standing"]
    _, trust = app.state.operating_authorization.current(
        session, data["policy_id"], datetime.now(UTC)
    )
    if use is not None:
        grant, _, _, _ = _bound(app, session, actor, row, use)
        if _binding(row, grant) != data:
            deny("STANDING_CREATION_REQUIRED")
    # current() already authenticates the combined reviewer, planner and evidence
    # digest. Match the proposed evidence against that same transaction's record.
    from app.self_improvement.backlog_repository import ImprovementBacklogRepository

    if plan.improvement_evidence is None or plan.improvement_evidence != (
        ImprovementBacklogRepository.development_evidence_in_session(session, row.task_id)
    ):
        deny("STANDING_REVIEW_REQUIRED")
    _limits(trust.standing, plan.selection, plan.limits)
    return sponsor


class OperatingDevelopment:
    def __init__(self, app):
        self.app = app
        self.git = app.state.self_build_git_service
        self.creator = app.state.self_build_creation_service
        self.leases = app.state.task_leases

    def reserve(self, actor, intent):
        """Resume from a lease and a protected journal without accepting a caller receipt."""
        from app.models.operational_authorization import PolicyWorkspaceRequest, UseRuntimeGrant

        auth = self.app.state.operating_authorization
        approval = auth.issue_standing(actor, intent)
        receipt = auth.standing_receipt(actor, approval.policy_id)
        values = dict(
            **intent.model_dump(), policy_id=approval.policy_id, receipt_id=receipt.receipt_id
        )
        grants = self.app.state.operating_runtime_grants
        request = RuntimeGrantIntent(**values)
        preview = grants.preview(actor, request)
        with self.leases.session_factory() as session:
            latest = grants._latest(session, preview.plan)
        grant = latest or grants.issue(
            actor,
            RuntimeGrantRequest(
                **values,
                expected_grant_plan_sha256=preview.plan_sha256,
            ),
        )
        use = UseRuntimeGrant(**values, grant_id=grant.grant_id)
        reservation = self.app.state.self_build_workspace_service.reserve_under_policy(
            actor,
            PolicyWorkspaceRequest(**values, runtime_grant_id=use.grant_id),
        )
        return reservation, use

    def _record(self, session, actor, row, use, service, kind, plan, *, risk=None):
        grant, approval, sponsor, scope = _bound(self.app, session, actor, row, use)
        service.operator(sponsor, row, session)
        if kind not in {INSPECT, CREATE}:
            from app.development_agent.native_queue import effect_window

            effect_window(self.app, session, actor, row, standing=True)
        elif monitor_cancelled():
            deny("DEVELOPMENT_AUTHORITY_LOST")
        binding = _binding(row, grant)
        prior = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == kind,
                AuditEventRow.actor == DECISION_ISSUER,
                AuditEventRow.task_id == row.task_id,
                AuditEventRow.payload["payload"]["standing"]["policy_id"].as_string()
                == grant.record.plan.policy_id,
            )
            .limit(2)
        ).all()
        serialized = plan.model_dump(mode="json")
        if prior:
            data = prior[0].payload.get("payload", {})
            if (
                len(prior) != 1
                or data.get("standing") != binding
                or data.get("plan") != serialized
                or data.get("risk") != risk
            ):
                deny("STANDING_DECISION_CONFLICT")
            decision_sponsor(self.app, session, actor, row, prior[0])
            return prior[0].id
        now = datetime.now(UTC)
        if not grant.record.issued_at <= now < grant.record.expires_at:
            deny("OPERATING_RUNTIME_GRANT_EXPIRED")
        expires = min(
            now + timedelta(seconds=scope.source_validation.lifetime_seconds),
            approval.policy.expires_at,
        )
        payload = {
            "plan": serialized,
            "issuedAt": now.isoformat(),
            "expiresAt": expires.isoformat(),
            "standing": binding,
            "risk": risk,
        }
        return self.app.state.operating_authorization.emit(
            session,
            kind,
            row.task_id,
            DECISION_ISSUER,
            {**payload, "decision_sha256": digest(payload)},
        )

    def materialize(self, actor, workspace_id, use):
        self.app.state.operating_authorization.trust()
        owner = {"worker_id": use.worker_id, "lease_token": use.lease_token}
        with self.leases._write() as session:
            row, plan = self.git.plan_in_session(actor, workspace_id, session)
            self.git.permission(actor, row.task_id, session)
            decision = self._record(session, actor, row, use, self.git, INSPECT, plan)
            previous = session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.event_type == "self_build.git_inspection.observed",
                    AuditEventRow.task_id == row.task_id,
                    AuditEventRow.actor == actor.actor_id,
                    AuditEventRow.payload["payload"]["approval_id"].as_string() == decision,
                )
                .limit(2)
            ).all()
            if len(previous) > 1:
                deny("STANDING_INSPECTION_AMBIGUOUS")
        self.leases.repository.refresh_event_cursor()
        if previous:
            observed = self.git.read(actor, workspace_id, previous[0].id)
        else:
            observed = self.git.inspect(
                actor,
                workspace_id,
                InspectRepositoryRequest(
                    **owner, approval_id=decision, expected_plan_hash=plan.plan_hash
                ),
            )
        with self.leases._write() as session:
            row, creation = self.creator.plan_in_session(
                actor, workspace_id, observed.inspection_id, session
            )
            self.creator.permission(actor, row, session)
            decision = self._record(session, actor, row, use, self.creator, CREATE, creation)
        self.leases.repository.refresh_event_cursor()
        authority = CreateWorkspaceRequest(
            **owner,
            inspection_id=observed.inspection_id,
            expected_plan_hash=creation.plan_hash,
            approval_id=decision,
        )
        self.creator.create(actor, workspace_id, authority)
        return authority

    def admit(self, actor, workspace_id, use, authority, selection, limits):
        worker = self.app.state.development_executor
        with self.leases.session_factory() as session:
            row = self.git.repository.lookup(session, workspace_id)
            _, _, _, scope = _bound(self.app, session, actor, row, use)
            _limits(scope, selection, limits)
        args = actor, workspace_id, authority, selection, limits
        plan = worker.dispatches.preview(*args)
        return worker.dispatches.admit(None, *args, plan.plan_hash, standing_use=use)

    def _apply(self, actor, workspace_id, use, authority, dispatch_id):
        from app.models.source_mutation import ApplySourceMutation

        worker = self.app.state.development_executor
        service = worker.mutations
        args = actor, workspace_id, authority, dispatch_id
        with self.leases._write() as session:
            root, record = worker.dispatches.check_in_session(*args, session, advancing=True)
            if root.approved_by != DECISION_ISSUER or record.editing_binding is None:
                deny("STANDING_ADMISSION_REQUIRED")
            record_id = record.editing_binding.editing_record_id
            source = worker.dispatches.validate_editing(session, root, record, record_id)
            row, plan, proposal, _, _ = service.plan_in_session(actor, record_id, session)
            _, _, _, scope = _bound(self.app, session, actor, row, use)
            paths = scope.source_validation.allowed_paths
            risk = classify_proposal(proposal.plan, paths)
            validation = proposal.plan.validation_plan
            if (
                source != proposal
                or row.id != workspace_id
                or risk == Risk.HIGH
                or proposal.plan.original_code_state.changes
                or validation.blocked_paths
                or validation.policy_digest != scope.source_validation.validation_policy_sha256
                or not {gate.gate for gate in validation.gates}.issubset(
                    scope.source_validation.allowed_gates
                )
                or not {edit.path for edit in source.plan.source_plan.changes}.issubset(
                    root.plan.selection.paths
                )
            ):
                deny("STANDING_SOURCE_REVIEW_REQUIRED")
            decision = self._record(
                session,
                actor,
                row,
                use,
                service,
                "self_build.source_mutation.approved",
                plan,
                risk=risk.value,
            )
        self.leases.repository.refresh_event_cursor()
        request = ApplySourceMutation(
            editing_record_id=record_id,
            expected_plan_hash=plan.plan_hash,
            approval_id=decision,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        worker.apply_approved(*args, request)
        return request, source, risk

    def _prepare(self, actor, workspace_id, use, authority, dispatch_id, mutation, source, risk):
        from app.models.git_commit import CommitMetadata, CommitPerson
        from app.models.git_commit_authorization import (
            CommitSelection,
            PrepareNativeCommitRequest,
            PreviewCommitPreparation,
        )
        from app.self_build.commit_service import APPROVED, INSPECTION_APPROVED

        service = self.app.state.self_build_commit_service
        person = CommitPerson(
            name="JARVIS",
            email="jarvis@localhost.invalid",
            timestamp=int(source.created_at.timestamp()),
            timezone="+0000",
        )
        selection = CommitSelection(
            source_edit_record_id=source.record_id,
            selection=tuple(change.path for change in source.plan.source_plan.changes),
            metadata=CommitMetadata(
                author=person,
                committer=person,
                message=f"Apply reviewed task {source.plan.task_id}\n",
            ),
        )
        inspection = service.inspection_plan(actor, workspace_id, selection)
        with self.leases._write() as session:
            row, attempt, _, creation, _ = service.live(actor, workspace_id, session)
            _, _, _, scope = _bound(self.app, session, actor, row, use)
            if (
                scope.native_commit_lifetime_seconds is None
                or attempt != inspection.attempt_id
                or creation.plan.plan_hash != inspection.creation_plan_hash
                or classify_proposal(source.plan, scope.source_validation.allowed_paths) != risk
                or risk == Risk.HIGH
            ):
                deny("STANDING_COMMIT_DENIED")
            inspection_id = self._record(
                session, actor, row, use, service, INSPECTION_APPROVED, inspection, risk=risk.value
            )
        self.leases.repository.refresh_event_cursor()
        preview = PreviewCommitPreparation(
            **selection.model_dump(),
            inspection_approval_id=inspection_id,
            expected_inspection_plan_hash=inspection.plan_hash,
        )

        def persist(plan, guard):
            with self.leases._write() as session:
                row, *_ = service.live(actor, workspace_id, session)
                if plan.inspection_plan != inspection:
                    deny("STANDING_COMMIT_DENIED")
                decision = self._record(
                    session, actor, row, use, service, APPROVED, plan, risk=risk.value
                )
                guard(check_authority=False)
            self.leases.repository.refresh_event_cursor()
            return PrepareNativeCommitRequest(
                **preview.model_dump(),
                command_id="prepare-" + dispatch_id,
                expected_plan_hash=plan.plan_hash,
                approval_id=decision,
                worker_id=authority.worker_id,
                lease_token=authority.lease_token,
            )

        request = service.measured(actor, workspace_id, preview, persist)
        self.app.state.development_executor.prepare_commit(
            actor, workspace_id, authority, dispatch_id, mutation, request
        )
        return request

    async def prepare(self, actor, workspace_id, use, authority, dispatch_id):
        monitor = GrantMonitor(self.app, actor, use)
        args = actor, workspace_id, monitor, authority, dispatch_id
        result = await monitor.run(self._apply, *args)
        return await monitor.run(self._prepare, *args, *result)

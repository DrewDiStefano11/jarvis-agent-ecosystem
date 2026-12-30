"""Preapproved stop-only maintenance over the existing native journal/runtime.

Unregistered by default. The protected registry and fixed native adapter factory
are deployment dependencies, never request/model callbacks. No VM start, guest
command, unregister, deletion, capacity release or stop-time authority creation.
"""

from datetime import UTC, datetime, timedelta
from functools import wraps
from pathlib import Path
from time import monotonic

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.agent_runtime.authorization import RuntimeActorContext
from app.agent_runtime.repository import RuntimeExecutionFence
from app.core.errors import DomainError
from app.db.models import (
    AgentPermissionAssignmentRow,
    AgentRuntimeAttemptRow,
    AgentRuntimeRunRow,
    AuditEventRow,
    DevelopmentWorkspaceRow,
    IdentityAgentRow,
    SystemStateRow,
    TaskRow,
    WorkerRow,
)
from app.development_validation.planner import digest
from app.models.agent_runtime import (
    AgentRunAttempt,
    AgentRunSnapshot,
    AgentRunSpecification,
    RecordCheckpointCommand,
)
from app.models.validation_cleanup import (
    ContainmentApproval,
    ContainmentEntry,
    ContainmentPlan,
    MaintenanceOwner,
    MaintenanceRequest,
    RegisteredValidationVm,
)
from app.operating_source_validation import SOURCE_DECISION
from app.repositories.task_leases import _utc
from app.validation_journal.guest_interlock import STOP_RESERVE_SECONDS
from app.validation_journal.reducer import ZERO_DIGEST, fold
from app.validation_journal.service import ValidationJournalService
from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport

MAINTENANCE_PERMISSION = "validation.maintenance_stop"
APPROVED = "development_validation.containment_approved"
ENTRY = "development_validation.containment_entry"


def refuse(code="CONTAINMENT_AUTHORITY_UNAVAILABLE"):
    raise DomainError(
        code, "Owned VM containment requires native reconciliation or intervention.", 409
    ) from None


def checked(method):
    @wraps(method)
    def invoke(*args, **kwargs):
        try:
            return method(*args, **kwargs)
        except (SQLAlchemyError, ValueError, TypeError, KeyError, AttributeError, OSError):
            refuse()

    return invoke


def policy_digest():
    root = Path(__file__).resolve().parents[1]
    names = (
        "validation_journal/containment.py",
        "validation_journal/guest_interlock.py",
        "models/validation_cleanup.py",
        "validation_runner/hyper_v.py",
        "validation_runner/guest_registry.py",
        "validation_runner/cleanup.py",
        "validation_journal/maintenance_watch.py",
        "validation_journal/maintenance_entry.py",
        "main.py",
        "repositories/sqlalchemy.py",
        "tool_execution/filesystem.py",
        "validation_journal/reducer.py",
        "repositories/task_leases.py",
        "agent_runtime/sqlalchemy_repository.py",
        "agent_runtime/authorization.py",
        "identity/service.py",
        "remote_control/access.py",
        "validation_journal/service.py",
    )
    return digest({name: digest((root / name).read_text(encoding="utf-8")) for name in names})


class OwnedVmContainmentService:
    def __init__(self, app, *, journal_service, registration_lookup, adapter_factory):
        if type(journal_service) is not ValidationJournalService or journal_service.app is not app:
            raise ValueError("Existing bound native journal required")
        if not callable(registration_lookup) or not callable(adapter_factory):
            raise ValueError("Protected registry and native adapter factory required")
        self.app, self.journal = app, journal_service
        self.runtime, self.leases = journal_service.runtime, journal_service.repository.leases
        self.identity = app.state.identity_service
        self.registration_lookup, self.adapter_factory = registration_lookup, adapter_factory

    @staticmethod
    def _state(session):
        # Reuse the existing global sequence/stop lock on row-locking databases.
        # SQLite _write already holds BEGIN IMMEDIATE. Missing state never grants
        # a stop-time exception or a second independently claimable effect.
        state = session.scalar(
            select(SystemStateRow)
            .where(SystemStateRow.id == 1)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if state is None:
            refuse("CONTAINMENT_RUNTIME_UNAVAILABLE")

    def _source(self, session, reference):
        supplied = self.registration_lookup(reference, session)
        if type(supplied) is not RegisteredValidationVm:
            refuse("CONTAINMENT_REGISTRATION_UNAVAILABLE")
        source = RegisteredValidationVm.model_validate(supplied.model_dump(mode="json"))
        registration, owner = source.registration, source.registration.owner
        entries = self.journal._entries(session, owner.task_id, source.journal_id)
        snapshot = fold(entries)
        workspace = session.get(DevelopmentWorkspaceRow, owner.workspace_id)
        approval = session.get(AuditEventRow, owner.approval_id)
        if (
            not entries
            or entries[0].entry_digest != registration.journal_digest
            or snapshot.intent.owner != owner
            or workspace is None
            or approval is None
            or (
                workspace.task_id,
                workspace.runtime_run_id,
                workspace.worker_id,
                workspace.lease_fingerprint,
            )
            != (owner.task_id, owner.runtime_run_id, owner.worker_id, owner.lease_fingerprint)
            or approval.event_type not in {"development_validation.approved", SOURCE_DECISION}
            or approval.task_id != owner.task_id
            or approval.actor == workspace.actor_id
            or approval.payload["payload"]["workspaceId"] != owner.workspace_id
            or approval.payload["payload"]["plan"] != snapshot.intent.plan.model_dump(mode="json")
        ):
            refuse("CONTAINMENT_SOURCE_CHANGED")
        if approval.event_type == SOURCE_DECISION:
            self.journal._approved_hash(session, workspace, snapshot)
        return source, workspace.actor_id, snapshot.intent.plan.execution_plan_hash

    def _permission(self, actor_id, source_task_id, session):
        principal = session.get(IdentityAgentRow, actor_id)
        if principal is None or not principal.is_enabled or principal.lifecycle_state != "active":
            refuse()
        if not self.identity.check_permission_resource_access(
            actor_id, MAINTENANCE_PERMISSION, "task", source_task_id, session=session
        ).allowed:
            refuse("CONTAINMENT_PERMISSION_DENIED")

    def require_stop_window(self, session, operator, monitor, task_id, stop_id, deadline):
        """Before a supervised boot, reserve the *whole* approved stop and settlement window.

        A currently valid short grant cannot support a later power-off. This is
        an admission condition only. Never impose a new minimum on a live stop.
        """
        requirements = (
            (operator, "remote.control", "administrative_function", "remote_control"),
            (operator, MAINTENANCE_PERMISSION, "task", task_id),
            (monitor, MAINTENANCE_PERMISSION, "task", task_id),
            (monitor, "runtime.read", "task", stop_id),
            (monitor, "runtime.checkpoint", "task", stop_id),
            (monitor, "runtime.complete", "task", stop_id),
        )
        for actor, key, kind, resource in requirements:
            decision = self.identity.check_permission_resource_access(
                actor, key, kind, resource, session=session
            )
            if not decision.allowed:
                refuse("CONTAINMENT_PERMISSION_DENIED")
            for matched in decision.matched_grants:
                if not matched.startswith("direct:"):
                    continue
                grant = session.get(AgentPermissionAssignmentRow, matched.removeprefix("direct:"))
                if (
                    grant is not None
                    and grant.agent_id == actor
                    and grant.effect == "allow"
                    and grant.resource_type == kind
                    and grant.resource_id == resource
                    and grant.revoked_at is None
                    and grant.expires_at
                    and _utc(grant.expires_at) >= deadline
                ):
                    break
            else:
                refuse("CONTAINMENT_AUTHORITY_EXPIRED")

    def _maintenance(self, actor, request, source, source_actor, session):
        request = MaintenanceRequest.model_validate(request.model_dump(mode="json"))
        original = source.registration.owner
        if (
            request.task_id == original.task_id
            or request.run_id == original.runtime_run_id
            or request.worker_id == original.worker_id
            or actor.actor_id == source_actor
        ):
            refuse("CONTAINMENT_SEPARATE_AUTHORITY_REQUIRED")
        self._permission(actor.actor_id, original.task_id, session)
        run = session.get(AgentRuntimeRunRow, request.run_id)
        task, worker = (
            session.get(TaskRow, request.task_id),
            session.get(WorkerRow, request.worker_id),
        )
        if run is None or task is None or worker is None or worker.status != "active":
            refuse()
        spec = AgentRunSpecification.model_validate_json(run.specification_json)
        snapshot = AgentRunSnapshot.model_validate_json(run.snapshot_json)
        if (
            snapshot.specification != spec
            or spec.run_id != request.run_id
            or spec.task_id != request.task_id
            or spec.agent_id != actor.actor_id
            or (run.task_id, run.agent_id, run.state, run.active_attempt_id)
            != (spec.task_id, spec.agent_id, "running", snapshot.active_attempt_id)
            or snapshot.state.value != "running"
            or not run.active_attempt_id
            or task.status in {"completed", "cancelled", "failed"}
            or (None if run.deadline is None else _utc(run.deadline)) != spec.deadline
            or spec.deadline is None
        ):
            refuse()
        attempt_row = session.get(AgentRuntimeAttemptRow, (run.active_attempt_id, run.run_id))
        attempt = AgentRunAttempt.model_validate_json(attempt_row.contract_json)
        if (
            attempt.state.value != "running"
            or attempt.executor_reference != request.worker_id
            or attempt.run_id != run.run_id
            or attempt.attempt_id != run.active_attempt_id
            or attempt.attempt_number != run.attempt_count
        ):
            refuse()
        self.runtime.authorizer.authorize(actor, "read", specification=spec, session=session)
        lease = self.leases._require_lease(
            session, request.task_id, request.worker_id, request.lease_token, datetime.now(UTC)
        )
        now = datetime.now(UTC)
        if any(
            value > now for value in (_utc(lease.acquired_at), spec.created_at, attempt.started_at)
        ):
            refuse("CONTAINMENT_CLOCK_UNAVAILABLE")
        deadline = min(
            _utc(lease.expires_at), spec.deadline, _utc(lease.acquired_at) + timedelta(seconds=300)
        )
        if deadline <= datetime.now(UTC):
            refuse("CONTAINMENT_AUTHORITY_EXPIRED")
        owner = MaintenanceOwner(
            task_id=request.task_id,
            run_id=request.run_id,
            attempt_id=run.active_attempt_id,
            actor_id=actor.actor_id,
            worker_id=request.worker_id,
            lease_fingerprint=digest(request.lease_token),
        )
        return owner, deadline

    def _operator(self, operator, plan, session):
        access = getattr(self.app.state, "remote_control_service", None)
        if access is None or operator.actor_id in {plan.owner.actor_id, plan.source_actor_id}:
            refuse("CONTAINMENT_INDEPENDENT_OPERATOR_REQUIRED")
        access.access.authorize_in_session(operator, "control", session)
        self._permission(operator.actor_id, plan.source.registration.owner.task_id, session)

    @checked
    def preview(self, actor, registration_id, request):
        with self.leases._write() as session:
            self._state(session)
            source, source_actor, execution_hash = self._source(session, registration_id)
            owner, deadline = self._maintenance(actor, request, source, source_actor, session)
            body = dict(
                registration_id=registration_id,
                source=source,
                source_actor_id=source_actor,
                execution_plan_hash=execution_hash,
                owner=owner,
                deadline=deadline,
                policy_digest=policy_digest(),
                native_policy_digest=self._native_policy(),
            )
            provisional = ContainmentPlan.model_construct(**body, plan_hash=ZERO_DIGEST)
            return ContainmentPlan.model_validate(
                {
                    **provisional.model_dump(mode="json"),
                    "plan_hash": digest(provisional.model_dump(mode="json", exclude={"plan_hash"})),
                }
            )

    @checked
    def approve(self, operator, actor, registration_id, request, expected_plan_hash):
        plan = self.preview(actor, registration_id, request)
        if plan.plan_hash != expected_plan_hash:
            refuse("CONTAINMENT_PLAN_CHANGED")
        with self.leases._write() as session:
            self._state(session)
            self.leases._require_execution_enabled(session)  # No new authority during stop.
            self._current(actor, request, plan, session)
            self._operator(operator, plan, session)
            prior = list(
                session.scalars(
                    select(AuditEventRow)
                    .where(
                        AuditEventRow.task_id == plan.owner.task_id,
                        AuditEventRow.event_type == APPROVED,
                    )
                    .limit(65)
                )
            )
            if len(prior) > 64:
                refuse()
            matches = []
            for event in prior:
                old = ContainmentPlan.model_validate(event.payload["payload"]["plan"])
                if old.plan_hash == plan.plan_hash:
                    if event.actor != operator.actor_id:
                        refuse()
                    matches.append(event)
            if len(matches) > 1:
                refuse()
            event = (
                matches[0]
                if matches
                else self.journal._emit(
                    session,
                    operator,
                    plan.owner.task_id,
                    "containment_approved",
                    {"plan": plan.model_dump(mode="json")},
                )
            )
            result = ContainmentApproval(
                approval_id=event.id, plan=plan, approved_by=operator.actor_id
            )
        self.leases.repository.refresh_event_cursor()
        return result

    def _current(self, actor, request, plan, session):
        self._state(session)
        plan = ContainmentPlan.model_validate(plan.model_dump(mode="json"))
        source, source_actor, execution_hash = self._source(session, plan.registration_id)
        owner, deadline = self._maintenance(actor, request, source, source_actor, session)
        if (
            source != plan.source
            or source_actor != plan.source_actor_id
            or owner != plan.owner
            or execution_hash != plan.execution_plan_hash
            or plan.policy_digest != policy_digest()
            or plan.native_policy_digest != self._native_policy()
            or deadline < plan.deadline
            or datetime.now(UTC) >= plan.deadline
        ):
            refuse("CONTAINMENT_PLAN_CHANGED")

    def _approved(self, actor, request, approval_id, session):
        event = session.get(AuditEventRow, approval_id)
        if event is None or event.event_type != APPROVED:
            refuse("CONTAINMENT_APPROVAL_REQUIRED")
        plan = ContainmentPlan.model_validate(event.payload["payload"]["plan"])
        if event.task_id != plan.owner.task_id or _utc(event.timestamp) > datetime.now(UTC):
            refuse()
        self._current(actor, request, plan, session)
        self._operator(
            RuntimeActorContext(actor_id=event.actor, stable_key="persisted-operator"),
            plan,
            session,
        )
        return plan

    @staticmethod
    def _effect(plan):
        return "containment-" + digest(["owned-vm-stop-v1", plan.plan_hash])[:40]

    def _history(self, plan, approval_id, session):
        # Decode before selecting by effect ID, so corrupt JSON cannot hide a claim.
        rows = list(
            session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.task_id == plan.owner.task_id, AuditEventRow.event_type == ENTRY
                )
                .order_by(AuditEventRow.sequence_number)
                .limit(513)
            )
        )
        if len(rows) > 512:
            refuse("CONTAINMENT_HISTORY_INVALID")
        entries, prior = [], ZERO_DIGEST
        transitions = {
            "intent": {"claimed"},
            "claimed": {"uncertain", "observed", "reconciled"},
            "uncertain": {"reconciled"},
            "observed": set(),
            "reconciled": set(),
        }
        for row in rows:
            entry = ContainmentEntry.model_validate(row.payload["payload"]["entry"])
            if (
                row.payload["payload"]["effectId"] != entry.effect_id
                or row.actor != plan.owner.actor_id
            ):
                refuse("CONTAINMENT_HISTORY_INVALID")
            if entry.effect_id != self._effect(plan):
                continue
            if (
                entry.approval_id != approval_id
                or entry.plan_hash != plan.plan_hash
                or entry.sequence != len(entries) + 1
                or entry.previous_digest != prior
                or entry.timestamp > datetime.now(UTC)
                or (not entries and entry.kind != "intent")
                or (entries and entry.kind not in transitions[entries[-1].kind])
            ):
                refuse("CONTAINMENT_HISTORY_INVALID")
            if entry.observation is not None and (
                entry.observation.binding != plan.source.registration.binding
                or entry.observation.state != "off"
            ):
                refuse("CONTAINMENT_HISTORY_INVALID")
            entries.append(entry)
            prior = entry.entry_digest
        return entries

    def _append(self, plan, approval_id, kind, actor, session, observation=None):
        history = self._history(plan, approval_id, session)
        body = dict(
            effect_id=self._effect(plan),
            approval_id=approval_id,
            plan_hash=plan.plan_hash,
            sequence=len(history) + 1,
            previous_digest=history[-1].entry_digest if history else ZERO_DIGEST,
            kind=kind,
            timestamp=datetime.now(UTC),
            observation=observation,
        )
        provisional = ContainmentEntry.model_construct(**body, entry_digest=ZERO_DIGEST)
        entry = ContainmentEntry.model_validate(
            {
                **provisional.model_dump(mode="json"),
                "entry_digest": digest(
                    provisional.model_dump(mode="json", exclude={"entry_digest"})
                ),
            }
        )
        self.journal._emit(
            session,
            actor,
            plan.owner.task_id,
            "containment_entry",
            {"effectId": entry.effect_id, "entry": entry.model_dump(mode="json")},
        )
        return self._history(plan, approval_id, session)[-1]

    def _checkpoint(self, actor, plan, intent):
        identifier = "containment-checkpoint-" + intent.effect_id
        metadata = {
            "effectId": intent.effect_id,
            "approvalId": intent.approval_id,
            "planHash": plan.plan_hash,
            "registrationId": plan.registration_id,
        }
        matches = [
            c
            for c in self.runtime.checkpoints_authorized(plan.owner.run_id, actor)
            if c.checkpoint_id == identifier
        ]
        if matches and (
            len(matches) != 1
            or matches[0].attempt_id != plan.owner.attempt_id
            or matches[0].integrity_digest != "sha256:" + intent.entry_digest
            or matches[0].state_reference != "validation-containment:" + intent.effect_id
            or matches[0].resume_cursor != "intent"
            or matches[0].metadata != metadata
        ):
            refuse("CONTAINMENT_CHECKPOINT_INVALID")
        return (matches[0] if matches else None), identifier, metadata

    @checked
    def prepare(self, actor, request, approval_id):
        with self.leases._write() as session:
            plan = self._approved(actor, request, approval_id, session)
            history = self._history(plan, approval_id, session)
            if not history:
                self.leases._require_execution_enabled(session)
                intent = self._append(plan, approval_id, "intent", actor, session)
            else:
                intent = history[0]
            checkpoint, identifier, metadata = self._checkpoint(actor, plan, intent)
            if checkpoint is None:
                self.leases._require_execution_enabled(session)
        self.leases.repository.refresh_event_cursor()
        if checkpoint is None:
            run = self.runtime.read_run_authorized(plan.owner.run_id, actor)

            def guard(session):
                checked_plan = self._approved(actor, request, approval_id, session)
                if checked_plan != plan or self._history(plan, approval_id, session) != [intent]:
                    refuse()

            self.runtime.handle_authorized(
                RecordCheckpointCommand(
                    run_id=plan.owner.run_id,
                    command_id="ack-" + identifier,
                    expected_run_version=run.version,
                    timestamp=datetime.now(UTC),
                    checkpoint_id=identifier,
                    attempt_id=plan.owner.attempt_id,
                    state_reference="validation-containment:" + intent.effect_id,
                    integrity_digest="sha256:" + intent.entry_digest,
                    resume_cursor="intent",
                    checkpoint_metadata=metadata,
                ),
                actor,
                require_execution_enabled=True,
                execution_fence=RuntimeExecutionFence(
                    task_id=request.task_id,
                    worker_id=request.worker_id,
                    lease_token=request.lease_token,
                ),
                commit_guard=guard,
            )
        if self._checkpoint(actor, plan, intent)[0] is None:
            refuse("CONTAINMENT_CHECKPOINT_REQUIRED")
        return intent

    def _acknowledged(self, actor, request, approval_id, session):
        plan = self._approved(actor, request, approval_id, session)
        history = self._history(plan, approval_id, session)
        if not history or self._checkpoint(actor, plan, history[0])[0] is None:
            refuse("CONTAINMENT_CHECKPOINT_REQUIRED")
        return plan, history

    def _native_guard(
        self, actor, request, approval_id, plan, *, verify_only=False, monitoring=False
    ):
        remaining = (plan.deadline - datetime.now(UTC)).total_seconds()
        # Monitoring has no stop permission. Bound it by the original
        # maintenance deadline, preserving time for three native calls.
        end = monotonic() + (
            min(remaining, 300) - STOP_RESERVE_SECONDS if monitoring else min(remaining, 120)
        )

        def guard(binding, operation):
            if (
                binding != plan.source.registration.binding
                or operation
                not in ({"inspect"} if verify_only or monitoring else {"stop", "inspect"})
                or monotonic() >= end
            ):
                refuse()
            with self.leases._write() as session:
                current, history = self._acknowledged(actor, request, approval_id, session)
                allowed = {"observed", "reconciled"} if verify_only else {"claimed", "uncertain"}
                if current != plan or history[-1].kind not in allowed:
                    refuse()
            # Storage/authorization may block: never carry an old monotonic
            # permit past its bound into the native process boundary.
            if monotonic() >= end:
                refuse("CONTAINMENT_AUTHORITY_EXPIRED")

        return guard

    @staticmethod
    def _configuration(adapter):
        native = adapter.transport
        return digest(
            {
                "executable": str(native.executable),
                "executable_digest": native.executable_digest,
                "script": str(native.script),
                "script_digest": native.script_digest,
                "system_root": str(native.system_root),
            }
        )

    def _native_policy(self):
        # Constructors only: any attempted native operation is refused here.
        # The deployment-owned factory is not supplied by an API/model caller.
        def deny_effect(binding, operation):
            refuse("CONTAINMENT_EFFECT_BEFORE_INTENT")

        return self._configuration(self._adapter(deny_effect))

    def _adapter(self, guard, expected_policy=None):
        adapter = self.adapter_factory(guard)
        if (
            type(adapter) is not NativeHyperVAdapter
            or type(adapter.transport) is not NativeHyperVTransport
            or adapter.guard is not guard
            or adapter.transport.guard is not guard
        ):
            refuse("CONTAINMENT_NATIVE_ADAPTER_REQUIRED")
        if expected_policy is not None and self._configuration(adapter) != expected_policy:
            refuse("CONTAINMENT_NATIVE_POLICY_CHANGED")
        return adapter

    def _finish(self, actor, request, approval_id, plan, observation, kind):
        if (
            observation.binding != plan.source.registration.binding
            or observation.state != "off"
            or not 0 <= (datetime.now(UTC) - observation.observed_at).total_seconds() <= 60
        ):
            refuse("CONTAINMENT_OBSERVATION_INVALID")
        with self.leases._write() as session:
            current, history = self._acknowledged(actor, request, approval_id, session)
            if current != plan or history[-1].kind not in {"claimed", "uncertain"}:
                refuse()
            result = self._append(plan, approval_id, kind, actor, session, observation)
        self.leases.repository.refresh_event_cursor()
        return result

    def _uncertain(self, actor, request, approval_id):
        try:
            with self.leases._write() as session:
                plan = self._approved(actor, request, approval_id, session)
                history = self._history(plan, approval_id, session)
                if history and history[-1].kind == "claimed":
                    self._append(plan, approval_id, "uncertain", actor, session)
            self.leases.repository.refresh_event_cursor()
        except Exception:
            pass  # The durable claim already means uncertain; never erase it.

    def _close_boot(self, adapter, plan, approval_id, *, reconciling=False):
        from app.validation_journal.guest_boot import GuestBootClaim
        from app.validation_journal.guest_interlock import close_start

        # The stop claim serializes against boot admission under the global
        # sequence lock. No new boot can be admitted after this point.
        with self.leases._write() as session:
            rows = list(
                session.scalars(
                    select(AuditEventRow)
                    .where(
                        AuditEventRow.task_id == plan.source.registration.owner.task_id,
                        AuditEventRow.event_type == "development_validation.guest_boot_claim",
                    )
                    .limit(513)
                )
            )
            if len(rows) > 512:
                refuse()
            claims = [
                GuestBootClaim.model_validate(row.payload["payload"]["claim"]) for row in rows
            ]
        owned = [c for c in claims if c.stop_approval_id == approval_id]
        if not owned:
            return
        binding = plan.source.registration.binding
        if (
            len(owned) != 1
            or owned[0].vm_id != binding.vm_id
            or owned[0].plan_hash != plan.execution_plan_hash
        ):
            refuse()
        remaining = min(300, (plan.deadline - datetime.now(UTC)).total_seconds())
        close_start(
            adapter,
            binding,
            digest(owned[0].model_dump(mode="json")),
            monitor_until=monotonic() + remaining - STOP_RESERVE_SECONDS,
            reconciling=reconciling,
        )

    @checked
    def verify_off(self, actor, request, approval_id):
        with self.leases._write() as session:
            plan, history = self._acknowledged(actor, request, approval_id, session)
            if history[-1].kind not in {"observed", "reconciled"}:
                refuse()
        guard = self._native_guard(actor, request, approval_id, plan, verify_only=True)
        observed = self._adapter(guard, plan.native_policy_digest).inspect(
            plan.source.registration.binding
        )
        if (
            observed.state != "off"
            or not 0 <= (datetime.now(UTC) - observed.observed_at).total_seconds() <= 60
        ):
            refuse("CONTAINMENT_OBSERVATION_INVALID")
        return observed

    @checked
    def stop(self, actor, request, approval_id):
        with self.leases._write() as session:
            plan, history = self._acknowledged(actor, request, approval_id, session)
            if history[-1].kind in {"observed", "reconciled"}:
                return history[-1]
            if history[-1].kind != "intent":
                refuse("CONTAINMENT_RECONCILIATION_REQUIRED")
            self._append(plan, approval_id, "claimed", actor, session)
        self.leases.repository.refresh_event_cursor()
        try:
            monitor = self._native_guard(actor, request, approval_id, plan, monitoring=True)
            self._close_boot(self._adapter(monitor, plan.native_policy_digest), plan, approval_id)
            # Only this original claimant may issue the single native stop.
            guard = self._native_guard(actor, request, approval_id, plan)
            result = self._adapter(guard, plan.native_policy_digest).stop(
                plan.source.registration.binding
            )
            return self._finish(actor, request, approval_id, plan, result, "observed")
        except BaseException:
            self._uncertain(actor, request, approval_id)
            raise

    @checked
    def reconcile(self, actor, request, approval_id):
        with self.leases._write() as session:
            plan, history = self._acknowledged(actor, request, approval_id, session)
            if history[-1].kind in {"observed", "reconciled"}:
                return history[-1]
            if history[-1].kind not in {"claimed", "uncertain"}:
                refuse("CONTAINMENT_RECONCILIATION_REQUIRED")
        guard = self._native_guard(actor, request, approval_id, plan)
        adapter = self._adapter(guard, plan.native_policy_digest)
        self._close_boot(adapter, plan, approval_id, reconciling=True)
        result = adapter.inspect(plan.source.registration.binding)
        return self._finish(actor, request, approval_id, plan, result, "reconciled")

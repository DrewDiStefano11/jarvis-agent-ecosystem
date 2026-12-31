"""Durable claim before a single protected VM boot. No generic VM operation."""

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.event import listen

from app.db.models import AuditEventRow
from app.models.development_validation import Contract, Digest
from app.models.native_delivery import NativeDeliveryIntent
from app.models.validation_execution import Identifier
from app.validation_journal.containment import OwnedVmContainmentService
from app.validation_journal.guest_command import _native_deadline, gate_deadline
from app.validation_journal.guest_interlock import SETTLEMENT_SECONDS, STOP_RESERVE_SECONDS
from app.validation_journal.native_delivery import NativeDeliveryJournal, pinned_delivery
from app.validation_journal.service import fail


class GuestBootClaim(Contract):
    journal_id: Identifier
    started_digest: Digest
    attachment_id: Identifier
    registration_id: Identifier
    enrollment_id: Identifier
    vm_id: UUID
    command_run_id: Identifier
    capsule_digest: Digest
    plan_hash: Digest
    stop_approval_id: Identifier
    activation_digest: Digest
    deadline: datetime

    @property
    def owner_key(self):
        return self.journal_id, self.started_digest


def refuse():
    fail(
        "GUEST_BOOT_UNAVAILABLE",
        "A new guest boot requires an unclaimed gate and preapproved containment.",
    )


def require_fresh_gate(snapshot):
    """Reserve a full boot and execution window before admitting new effects."""
    if not snapshot.steps or snapshot.steps[-1].state != "started":
        refuse()
    end = gate_deadline(snapshot, snapshot.steps[-1].gate)
    latest = end - timedelta(seconds=300 - STOP_RESERVE_SECONDS - SETTLEMENT_SECONDS)
    if datetime.now(UTC) >= latest:
        fail("GUEST_BOOT_UNAVAILABLE", "Insufficient time on the original started gate.")
    return latest


class GuestBootFence:
    """Bound only by protected deployment, never a request, VM or model."""

    def __init__(
        self,
        delivery,
        containment,
        *,
        maintenance_actor,
        maintenance_request,
        stop_approval_id,
        registration_id,
        enrollment_id,
        activation_digest,
        authority_check,
    ):
        if (
            type(delivery) is not NativeDeliveryJournal
            or type(containment) is not OwnedVmContainmentService
            or containment.journal is not delivery.service
            or not callable(authority_check)
        ):
            refuse()
        self.delivery, self.containment = delivery, containment
        self.actor, self.request = maintenance_actor, maintenance_request
        self.approval, self.registration = stop_approval_id, registration_id
        self.enrollment, self.activation = enrollment_id, activation_digest
        self.guard = authority_check

    def with_source(self, operation):
        return self.delivery.with_source(operation)

    @pinned_delivery
    def _check(self, intent, capsule, existing, *, recover_attachment=False):
        self.guard()
        delivery = self.delivery
        intent = NativeDeliveryIntent.model_validate(intent.model_dump(mode="json"))
        with delivery._started_scope(intent, capsule, recover_attachment=recover_attachment) as (
            session,
            snapshot,
            step,
            selected,
        ):
            stop = self.containment._approved(self.actor, self.request, self.approval, session)
            if (
                stop.registration_id != self.registration
                or stop.source.registration != intent.registration
                or stop.source.journal_id != delivery.journal_id
                or stop.execution_plan_hash != intent.execution_plan_hash
            ):
                refuse()
            if existing is None and getattr(
                self.containment.app.state, "supervised_validation", None
            ):
                self.containment.require_stop_window(
                    session,
                    self.containment.app.state.settings.remote_operator_id,
                    self.actor.actor_id,
                    intent.registration.owner.task_id,
                    self.request.task_id,
                    stop.deadline,
                )
            history = self.containment._history(stop, self.approval, session)
            if (
                len(history) != 1
                or history[0].kind != "intent"
                or self.containment._checkpoint(self.actor, stop, history[0])[0] is None
            ):
                refuse()
            # Never spend the entire maintenance window on execution.
            deadline = min(
                stop.deadline - timedelta(seconds=STOP_RESERVE_SECONDS + SETTLEMENT_SECONDS),
                self._deadline(snapshot, selected, session),
            )
            if existing is not None:
                if existing.deadline > deadline:
                    refuse()
                deadline = existing.deadline
            claim = GuestBootClaim(
                journal_id=delivery.journal_id,
                started_digest=snapshot.digest,
                attachment_id=intent.effect_id,
                registration_id=self.registration,
                enrollment_id=self.enrollment,
                vm_id=intent.registration.binding.vm_id,
                command_run_id=step.command_run_id,
                capsule_digest=intent.capsule_digest,
                plan_hash=intent.execution_plan_hash,
                stop_approval_id=self.approval,
                activation_digest=self.activation,
                deadline=deadline,
            )
            if (
                not claim.vm_id.int
                or datetime.now(UTC) >= deadline
                or (existing is not None and claim != existing)
            ):
                refuse()
            claims = self._claims(session, snapshot.intent.owner.task_id)
            seen = [previous for previous in claims if self._same_effect(previous, claim)]
            self.guard()

            def require_time(transaction):
                transaction.flush()
                if existing is None:
                    require_fresh_gate(snapshot)
                if datetime.now(UTC) >= deadline:
                    refuse()

            require_time(session)
            listen(session, "before_commit", require_time, once=True)
            if existing is None:
                if seen or len(claims) >= 512:
                    refuse()
                if recover_attachment:
                    return claim
                delivery.service._emit(
                    session,
                    delivery.actor,
                    snapshot.intent.owner.task_id,
                    "guest_boot_claim",
                    {"claim": claim.model_dump(mode="json")},
                )
            elif seen != [claim]:
                refuse()
        return claim

    @staticmethod
    def _claims(session, task_id):
        rows = list(
            session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.task_id == task_id,
                    AuditEventRow.event_type == "development_validation.guest_boot_claim",
                )
                .limit(513)
            )
        )
        if len(rows) > 512:
            refuse()
        return [GuestBootClaim.model_validate(row.payload["payload"]["claim"]) for row in rows]

    @staticmethod
    def _same_effect(previous, claim):
        return (
            previous.owner_key == claim.owner_key
            or previous.attachment_id == claim.attachment_id
            or previous.stop_approval_id == claim.stop_approval_id
            or previous.command_run_id == claim.command_run_id
        )

    @pinned_delivery
    def recover_measurement(self, intent, *, allow_started_successor=False):
        """Reopen the measurement bound to the original persisted boot claim."""
        self.guard()
        with self.delivery.service.repository.leases._write() as session:
            self.delivery._fence(session, intent)
            claims = self._claims(session, intent.registration.owner.task_id)
            matches = [claim for claim in claims if claim.attachment_id == intent.effect_id]
            if len(matches) != 1:
                refuse()
            claim = matches[0]
            if [previous for previous in claims if self._same_effect(previous, claim)] != [
                claim
            ] or (
                claim.registration_id,
                claim.enrollment_id,
                claim.activation_digest,
                claim.stop_approval_id,
            ) != (self.registration, self.enrollment, self.activation, self.approval):
                refuse()
        return self.measured(
            intent, claim, allow_next_intent=True, allow_started_successor=allow_started_successor
        )

    def _deadline(self, snapshot, selected, session):
        from types import SimpleNamespace

        scope = SimpleNamespace(owner=snapshot.intent.owner, gate=selected.gate)
        return _native_deadline(
            self.delivery.service,
            self.delivery.actor,
            self.delivery.request,
            scope,
            snapshot,
            session,
        )

    def require_unclaimed_attachment(self, intent, capsule):
        """Check the original live gate before inspecting an already-claimed attachment."""
        self._check(intent, capsule, None, recover_attachment=True)

    def claim(self, intent, capsule):
        claim = self._check(intent, capsule, None)
        self.delivery.service.repository.leases.repository.refresh_event_cursor()
        self.require_current(intent, capsule, claim)
        return claim

    def require_current(self, intent, capsule, claim):
        if type(claim) is not GuestBootClaim:
            refuse()
        self._check(intent, capsule, claim)
        self.guard()
        if datetime.now(UTC) >= claim.deadline:
            refuse()

    @contextmanager
    def running_gate(
        self,
        delivery,
        intent,
        capsule,
        *,
        registry_root,
        enrollment_digest,
        start_script_digest,
        claim,
        cutoff,
    ):
        """Only inside an enrolled, pinned source session with a separate live cutoff."""
        import os
        from pathlib import Path

        from app.development_validation.planner import digest
        from app.validation_journal.guest_cutoff import CutoffClient
        from app.validation_runner.guest_registry import pinned_offline_vm
        from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport
        from app.validation_runner.media import NativeMediaDelivery, pinned_source_media

        if (
            os.name != "nt"
            or type(delivery) is not NativeMediaDelivery
            or delivery.effects is not self.delivery
            or type(delivery.adapter) is not NativeHyperVAdapter
            or type(delivery.adapter.transport) is not NativeHyperVTransport
            or type(cutoff) is not CutoffClient
        ):
            refuse()
        binding = intent.registration.binding
        transport = delivery.adapter.transport
        if (
            transport.script.parent != Path(registry_root)
            or self.containment._configuration(delivery.adapter)
            != self.containment._native_policy()
        ):
            refuse()
        source = delivery.root / intent.registration.allocation_name / "source.iso"
        script = Path(registry_root) / "start-enrolled-guest.ps1"
        if not source.is_absolute() or str(source).startswith("\\\\") or ".." in source.parts:
            refuse()
        with (
            pinned_source_media(
                delivery.root,
                intent.registration,
                capsule,
                capsule.execution_plan,
                image_digest=intent.image_digest,
                image_byte_count=intent.image_byte_count,
                authority_check=delivery.guard,
            ) as pinned,
            pinned_offline_vm(
                registry_root,
                enrollment_digest,
                intent.registration,
                delivery.adapter,
                authority_check=self.guard,
            ) as enrolled,
        ):
            if pinned != source or enrolled != self.enrollment:
                refuse()
            identity = digest(claim.model_dump(mode="json"))

            def guard():
                self.require_current(intent, capsule, claim)
                cutoff.check(claim)
                if datetime.now(UTC) >= claim.deadline:
                    refuse()

            guard()
            args = [
                "-ActivationDigest",
                claim.activation_digest,
                "-EnrollmentDigest",
                enrollment_digest,
                "-ClaimDigest",
                identity,
                "-SourceDigest",
                intent.image_digest,
                "-OwnerDigest",
                binding.ownership_digest,
                "-SourcePath",
                str(source),
                "-VmId",
                str(binding.vm_id),
                "-HostGuid",
                str(binding.host_machine_guid),
                "-DeadlineMs",
                str(int(claim.deadline.timestamp() * 1000)),
            ]
            try:
                result = transport._pinned_powershell(
                    script, start_script_digest, args, guard, timeout=180
                )
                if result != {
                    "vmId": str(binding.vm_id),
                    "claimDigest": identity,
                    "state": "running",
                    "commandOutcome": "unmeasured",
                }:
                    refuse()
                guard()
                if delivery.adapter.inspect(binding).state != "running":
                    refuse()
                guard()
                yield claim
            finally:
                # Maintenance has independent authority, surviving execution revocation.
                try:
                    cutoff.pipe.close()
                    monitor = getattr(cutoff, "monitor", None)
                    if monitor is not None:
                        monitor.join(20)
                finally:
                    # Re-read the original durable observation, or perform the
                    # one approved stop if the peer died before claiming it.
                    self.stop_owned(binding)

    def stop_owned(self, binding):
        stopped = self.containment.stop(self.actor, self.request, self.approval)
        if (
            stopped.observation is None
            or stopped.observation.binding != binding
            or stopped.observation.state != "off"
            or self.containment.verify_off(self.actor, self.request, self.approval).binding
            != binding
        ):
            refuse()

    @pinned_delivery
    def measured(self, intent, claim, *, allow_next_intent=False, allow_started_successor=False):
        journal = self.delivery
        service = journal.service
        self.guard()
        with service.repository.leases._write() as session:
            _, snapshot = journal._fence(session, intent)
            history = service._entries(
                session, intent.registration.owner.task_id, journal.journal_id
            )
            suffix = tuple(entry.kind for entry in history[-2:])
            pending = allow_next_intent and suffix == ("step_result", "step_intent")
            started = allow_started_successor and suffix == ("step_intent", "step_started")
            finalized = allow_started_successor and suffix == ("step_result", "finalized")
            history_offset = 2 if started else int(pending or finalized)
            step_offset = int(pending or started)
            if (
                snapshot.intent.owner != intent.registration.owner
                or snapshot.intent.plan.execution_plan_hash != claim.plan_hash
                or claim.journal_id != journal.journal_id
                or claim.attachment_id != intent.effect_id
                or claim.capsule_digest != intent.capsule_digest
                or claim.vm_id != intent.registration.binding.vm_id
                or len(history) < 2 + history_offset
                or history[-2 - history_offset].kind != "step_started"
                or history[-2 - history_offset].entry_digest != claim.started_digest
                or history[-2 - history_offset].command_run_id != claim.command_run_id
                or len(snapshot.steps) <= step_offset
            ):
                refuse()
            step = snapshot.steps[-1 - step_offset]
            if (
                step.command_run_id != claim.command_run_id
                or step.state != "measured"
                or step.receipt is None
                or step.receipt.measurement.native_observation_digest is None
                or step.receipt.measurement.guest_binding_digest is None
                or (history_offset and step.receipt.measurement.outcome != "passed")
            ):
                refuse()
            service.verifier.verify(step.receipt)
            if started and any(
                other.owner_key == (journal.journal_id, snapshot.digest)
                or other.command_run_id == snapshot.steps[-1].command_run_id
                for other in self._claims(session, intent.registration.owner.task_id)
            ):
                refuse()
        self.guard()
        return snapshot

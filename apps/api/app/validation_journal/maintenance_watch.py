"""Recover the original stop assignment inside the protected watchdog process."""

import sys
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import select

from app.db.models import AuditEventRow, TaskLeaseRow
from app.development_validation.planner import digest
from app.models.native_delivery import NativeDeliveryEntry, NativeDeliveryIntent
from app.models.validation_cleanup import ContainmentPlan, MaintenanceRequest
from app.models.validation_journal import JournalRequest
from app.validation_journal.containment import APPROVED, OwnedVmContainmentService, checked
from app.validation_journal.guest_boot import GuestBootClaim, GuestBootFence, refuse
from app.validation_journal.native_delivery import NativeDeliveryJournal
from app.validation_journal.service import ValidationJournalService
from app.validation_runner.guest_registry import (
    pinned_storage_registration,
    read_maintenance_enrollment,
)
from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport
from app.validation_runner.media import NativeMediaDelivery, reopen_source_capsule


@dataclass(frozen=True, slots=True)
class MaintenanceWatchContext:
    """Independently opened native services and protected enrollment pins."""

    containment: OwnedVmContainmentService
    storage_root: Path
    native_identity_verifier: Callable
    registration_id: str
    enrollment_id: str
    activation_digest: str
    authority_check: Callable[[], None]

    def media_delivery(self, effects, attachment):
        """Compose source delivery for one pinned attachment, with no stop authority."""
        if (
            type(effects) is not NativeDeliveryJournal
            or effects.service is not self.containment.journal
            or type(attachment) is not NativeDeliveryIntent
            or attachment.operation != "attach_media"
        ):
            refuse()
        attachment = NativeDeliveryIntent.model_validate(attachment.model_dump(mode="json"))
        self.authority_check()
        effects.require_acknowledged(attachment, original_only=True)
        registration = attachment.registration
        binding = registration.binding
        medium = (
            self.storage_root / registration.allocation_name / "source.iso",
            attachment.image_digest,
            attachment.image_byte_count,
        )

        def native_guard(candidate, operation):
            self.authority_check()
            if candidate != binding or operation not in {
                "inspect",
                "attach_media",
                "detach_media",
                "inspect_media",
            }:
                refuse()

        def media_guard(candidate, operation, selected):
            native_guard(candidate, operation)
            if selected != medium:
                refuse()
            effects.authorize_media(attachment, operation)

        def source_guard(root, candidate, capsule, plan):
            self.authority_check()
            if (
                root != self.storage_root
                or candidate != registration
                or capsule.capsule_digest != attachment.capsule_digest
                or plan.execution_plan_hash != attachment.execution_plan_hash
            ):
                refuse()
            effects.require_acknowledged(attachment, original_only=True)

        pinned = self.containment._adapter(native_guard).transport
        transport = NativeHyperVTransport(
            executable=pinned.executable,
            executable_digest=pinned.executable_digest,
            script=pinned.script,
            script_digest=pinned.script_digest,
            system_root=pinned.system_root,
            authority_check=native_guard,
            media_authority_check=media_guard,
        )
        return NativeMediaDelivery(
            NativeHyperVAdapter(transport, authority_check=native_guard),
            root=self.storage_root,
            authority_check=source_guard,
            durable_effect=effects,
        )

    @checked
    def reopen(self, claim):
        if (
            type(claim) is not GuestBootClaim
            or claim.registration_id != self.registration_id
            or claim.enrollment_id != self.enrollment_id
            or claim.activation_digest != self.activation_digest
        ):
            refuse()
        fence, intent, capsule = self._resolve(
            claim.attachment_id, claim.stop_approval_id, claim=claim
        )
        fence.require_current(intent, capsule, claim)
        return fence, intent, capsule

    @checked
    def open_prepared_gate(self, attachment_id, stop_approval_id, *, recover_attachment=False):
        """Resolve a stopped gate from its original attachment and maintenance approval."""
        fence, intent, capsule = self._resolve(
            attachment_id, stop_approval_id, recover_attachment=recover_attachment
        )
        if recover_attachment:
            fence.require_unclaimed_attachment(intent, capsule)
        else:

            def check():
                with fence.delivery._started_scope(intent, capsule, preboot=True):
                    pass

            fence.delivery.with_source(check)
        return fence, intent, capsule

    @checked
    def open_settled_gate(self, attachment_id, stop_approval_id):
        """Reopen settled journal effects without preparing any native operation."""
        fence, intent, _ = self._resolve(attachment_id, stop_approval_id, settled=True)
        return fence, intent

    def _resolve(
        self,
        attachment_id,
        stop_approval_id,
        *,
        claim=None,
        settled=False,
        recover_attachment=False,
    ):
        if (
            type(self.containment) is not OwnedVmContainmentService
            or not callable(self.authority_check)
            or not callable(self.native_identity_verifier)
        ):
            refuse()
        self.authority_check()
        with self.containment.leases._write() as session:
            approval = session.get(AuditEventRow, stop_approval_id)
            if approval is None or approval.event_type != APPROVED:
                refuse()
            plan = ContainmentPlan.model_validate(approval.payload["payload"]["plan"])
            if plan.registration_id != self.registration_id or (
                claim is not None
                and (
                    plan.source.journal_id != claim.journal_id
                    or plan.source.registration.binding.vm_id != claim.vm_id
                    or plan.execution_plan_hash != claim.plan_hash
                )
            ):
                refuse()
            owner = plan.owner
            source = plan.source.registration.owner
            lease_token = self._original_lease(session, owner)
            source_token = self._original_lease(session, source)
            events = tuple(
                session.scalars(
                    select(AuditEventRow)
                    .where(
                        AuditEventRow.task_id == source.task_id,
                        AuditEventRow.event_type == "development_validation.native_delivery",
                        AuditEventRow.payload["payload"]["effectId"].as_string() == attachment_id,
                    )
                    .order_by(AuditEventRow.sequence_number)
                    .limit(1)
                )
            )
            if not events:
                refuse()
            origin = NativeDeliveryEntry.model_validate(events[0].payload["payload"]["entry"])
            intent = origin.intent
            if (
                origin.kind != "intent"
                or origin.effect_id != attachment_id
                or intent.effect_id != attachment_id
                or intent.operation != "attach_media"
                or intent.registration != plan.source.registration
                or intent.validation_journal_id != plan.source.journal_id
                or intent.execution_plan_hash != plan.execution_plan_hash
                or (claim is not None and intent.capsule_digest != claim.capsule_digest)
            ):
                refuse()

        runtime = self.containment.runtime
        request = MaintenanceRequest(
            task_id=owner.task_id,
            run_id=owner.run_id,
            worker_id=owner.worker_id,
            lease_token=lease_token,
        )
        delivery = NativeDeliveryJournal(
            self.containment.journal,
            runtime.authenticate_actor(plan.source_actor_id),
            source.workspace_id,
            JournalRequest(
                expected_plan_hash=plan.execution_plan_hash,
                approval_id=source.approval_id,
                worker_id=source.worker_id,
                lease_token=source_token,
            ),
            plan.source.journal_id,
            native_identity_verifier=self.native_identity_verifier,
        )
        actor = runtime.authenticate_actor(owner.actor_id)

        def media_guard():
            self.authority_check()
            deadline = claim.deadline if claim is not None else plan.deadline
            if datetime.now(UTC) >= deadline:
                refuse()

        # Authenticate the journal's image digest before parsing the ISO. The
        # full live fence runs again after this read, before the peer can arm.
        media_guard()

        def check():
            with self.containment.leases._write() as session:
                current, history = self.containment._acknowledged(
                    actor, request, stop_approval_id, session
                )
                delivery._fence(session, intent)
                attached = delivery._history(session, intent)
                stop_ready = (
                    history[-1].kind in {"observed", "reconciled"}
                    if settled
                    else len(history) == 1 and history[0].kind == "intent"
                )
                attachment_states = {"observed", "reconciled"} if settled or claim else {"intent"}
                if recover_attachment:
                    attachment_states = {"claimed", "uncertain", "observed", "reconciled"}
                if (
                    current != plan
                    or not stop_ready
                    or not attached
                    or attached[-1].kind not in attachment_states
                    or delivery._checkpoint(intent, attached[0 if recover_attachment else -1])[0]
                    is None
                ):
                    refuse()

        delivery.with_source(check)

        capsule = (
            None
            if settled
            else reopen_source_capsule(self.storage_root, intent, authority_check=media_guard)
        )
        fence = GuestBootFence(
            delivery,
            self.containment,
            maintenance_actor=actor,
            maintenance_request=request,
            stop_approval_id=stop_approval_id,
            registration_id=self.registration_id,
            enrollment_id=self.enrollment_id,
            activation_digest=self.activation_digest,
            authority_check=self.authority_check,
        )
        return fence, intent, capsule

    @staticmethod
    def _original_lease(session, owner):
        lease = session.get(TaskLeaseRow, owner.task_id)
        if (
            lease is None
            or lease.worker_id != owner.worker_id
            or digest(lease.lease_token) != owner.lease_fingerprint
        ):
            refuse()
        return lease.lease_token


@dataclass(frozen=True, slots=True)
class MaintenanceDeploymentPins:
    registry_root: Path
    storage_root: Path
    system_root: Path
    registration_id: str
    enrollment_id: str
    storage_digest: str
    enrollment_digest: str
    activation_digest: str
    powershell_digest: str


@contextmanager
def pinned_maintenance_watch(journal, pins, *, authority_check):
    """Compose the stop-only native watchdog from a fresh protected journal."""
    if (
        not sys.flags.isolated
        or type(journal) is not ValidationJournalService
        or type(pins) is not MaintenanceDeploymentPins
        or not callable(authority_check)
    ):
        refuse()
    authority_check()
    with pinned_storage_registration(pins.registry_root, pins.storage_digest) as registered:
        enrollment = read_maintenance_enrollment(
            pins.registry_root,
            pins.enrollment_digest,
            registered.registration.binding,
            pins.enrollment_id,
        )
        script_name = "hyper-v-validation-control.ps1"
        active = True

        def require_current():
            if not active:
                refuse()
            authority_check()

        def lookup(reference, _session):
            require_current()
            if reference != pins.registration_id:
                refuse()
            return registered

        def verify_identity(registration, _session):
            require_current()
            if registration != registered.registration:
                refuse()

        def adapter_factory(guard):
            transport = NativeHyperVTransport(
                executable=pins.system_root / "System32/WindowsPowerShell/v1.0/powershell.exe",
                executable_digest=pins.powershell_digest,
                script=pins.registry_root / script_name,
                script_digest=enrollment.records[script_name],
                system_root=pins.system_root,
                authority_check=guard,
            )
            return NativeHyperVAdapter(transport, authority_check=guard)

        containment = OwnedVmContainmentService(
            journal.app,
            journal_service=journal,
            registration_lookup=lookup,
            adapter_factory=adapter_factory,
        )
        try:
            yield MaintenanceWatchContext(
                containment=containment,
                storage_root=pins.storage_root,
                native_identity_verifier=verify_identity,
                registration_id=pins.registration_id,
                enrollment_id=pins.enrollment_id,
                activation_digest=pins.activation_digest,
                authority_check=require_current,
            )
        finally:
            active = False

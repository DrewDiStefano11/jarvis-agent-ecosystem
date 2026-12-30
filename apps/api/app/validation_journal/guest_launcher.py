"""Single-gate protected composition. No route, worker registration or authority grants."""

import multiprocessing
import os
import sys
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime
from hashlib import sha256
from pathlib import Path
from time import monotonic
from types import FunctionType
from typing import NamedTuple

from app.models.development_validation import Digest
from app.models.guest_observation import GuestCommandBinding
from app.models.native_delivery import NativeDeliveryIntent
from app.models.validation_cleanup import StorageRegistration
from app.models.validation_execution import Identifier
from app.models.validation_journal import JournalSnapshot
from app.validation_journal.guest_boot import GuestBootClaim, GuestBootFence, refuse
from app.validation_journal.guest_cutoff import CutoffClient, watch_boot
from app.validation_journal.maintenance_entry import (
    collector_provider,
    open_protected_controller,
    preflight_protected_maintenance,
    reopen_protected_maintenance,
    with_supervised_source,
)
from app.validation_journal.maintenance_watch import MaintenanceWatchContext
from app.validation_runner.guest_backend import PublicationProfile
from app.validation_runner.guest_evidence import GuestEvidenceCollector
from app.validation_runner.guest_partition import (
    SealedGuestPartition,
    seal_assigned_guest_partition,
)
from app.validation_runner.guest_registry import (
    enrolled_source_session,
    read_maintenance_enrollment,
    verify_protected_start,
)
from app.validation_runner.isolation import provisioning_digest
from app.validation_runner.media import (
    NativeMediaDelivery,
    pinned_source_media,
    reopen_source_capsule,
)
from app.validation_runner.source_storage import (
    StagedSource,
    stage_native_source,
    staged_source_delivery,
)
from app.validation_runner.source_transfer import NativeValidationTransfer
from app.validation_runner.windows_credential_store import (
    WindowsCollectorKey,
    load_staged_guest_channel_keys,
)


@dataclass(frozen=True, slots=True)
class SuccessorPartition:
    """Offline builder output and independently reviewed inputs for one assignment."""

    release: str
    path: Path
    layout: bytes
    layout_digest: str
    template_digest: str


class ProtectedSuccessor(NamedTuple):
    snapshot: JournalSnapshot
    source: StagedSource | None
    attachment: NativeDeliveryIntent | None
    preboot_bundle: bytes | None
    sealed_partition: SealedGuestPartition | None = None


def run_configured_protected_gate(
    attachment_id,
    stop_approval_id,
    *,
    release,
    command_key_id,
    observation_key_id,
    start_script_digest,
    boundary_check=None,
    advance_after_settlement=False,
    recover_attachment=False,
):
    """Run one already-prepared gate using only the installed profile and durable IDs."""
    with open_protected_controller() as (root, profile, context):
        fence, attachment, capsule = context.open_prepared_gate(
            attachment_id, stop_approval_id, recover_attachment=recover_attachment
        )
        measured = run_enrolled_protected_gate(
            fence,
            context,
            attachment.registration,
            capsule,
            registry_root=root,
            enrollment_digest=profile.enrollment_digest,
            start_script_digest=start_script_digest,
            image_digest=attachment.image_digest,
            image_byte_count=attachment.image_byte_count,
            release=release,
            command_key_id=command_key_id,
            observation_key_id=observation_key_id,
            boundary_check=boundary_check,
            collector_id=profile.collector_id,
            receipt_key_id=profile.receipt_key_id,
            receipt_key_provider=(
                collector_provider(profile)
                if getattr(profile, "supervised", None)
                else WindowsCollectorKey()
            ),
            attachment=attachment,
            recover_attachment=recover_attachment,
        )
        if not advance_after_settlement:
            return measured
        return _advance_settled_gate(fence, attachment, measured)


def advance_configured_settled_gate(attachment_id, stop_approval_id, *, recover_detachment=False):
    """Advance after verified stop, optionally finishing the original media effect."""
    with open_protected_controller() as (_, _, context):
        fence, attachment = context.open_settled_gate(attachment_id, stop_approval_id)
        measured = fence.recover_measurement(attachment)
        if recover_detachment:
            _recover_detachment(context, fence, attachment, measured)
        return _advance_settled_gate(fence, attachment, measured)


def stage_configured_successor_gate(
    attachment_id,
    stop_approval_id,
    *,
    recover_detachment=False,
    resume_registration_digest=None,
    guest_profile: PublicationProfile | None = None,
    command_key_id: str | None = None,
    observation_key_id: str | None = None,
    partition: SuccessorPartition | None = None,
):
    """Advance and stage a successor, or seal its assigned disk on a pinned resume."""
    from pydantic import TypeAdapter

    if partition is not None:
        if (
            type(partition) is not SuccessorPartition
            or resume_registration_digest is None
            or guest_profile is None
        ):
            refuse()
        TypeAdapter(Digest).validate_python(partition.template_digest)
    if guest_profile is None:
        if command_key_id is not None or observation_key_id is not None:
            refuse()
    else:
        if type(guest_profile) is not PublicationProfile or command_key_id == observation_key_id:
            refuse()
        guest_profile = PublicationProfile.model_validate(guest_profile.model_dump(mode="json"))
        names = TypeAdapter(Identifier)
        command_key_id = names.validate_python(command_key_id)
        observation_key_id = names.validate_python(observation_key_id)
    with open_protected_controller() as (root, profile, context):
        fence, attachment = context.open_settled_gate(attachment_id, stop_approval_id)
        if guest_profile is not None and (
            provisioning_digest(guest_profile.provisioning)
            != attachment.registration.binding.provisioning_digest
        ):
            refuse()
        measured = fence.recover_measurement(attachment, allow_started_successor=True)
        if recover_detachment:
            _recover_detachment(context, fence, attachment, measured)
        successor = _advance_settled_gate(fence, attachment, measured)
        if successor.state == "finalized" or successor.steps[-1].gate == "repository_integrity":
            if resume_registration_digest is not None:
                refuse()
            return ProtectedSuccessor(successor, None, None, None)
        effects = fence.delivery
        journal = effects.service
        transfer = NativeValidationTransfer(journal_service=journal, reader=journal.state_reader)
        staged, intent = stage_native_source(
            transfer,
            effects.actor,
            effects.workspace_id,
            effects.request,
            effects.journal_id,
            storage_root=context.storage_root,
            registry_root=root,
            enrollment_digest=profile.enrollment_digest,
            enrollment_id=fence.enrollment,
            binding=attachment.registration.binding,
            authority_check=fence.guard,
            resume_registration_digest=resume_registration_digest,
            expected_snapshot_digest=successor.digest,
        )
        bundle = sealed = None
        if guest_profile is not None:
            delivery = staged_source_delivery(
                journal,
                effects.actor,
                effects.workspace_id,
                effects.request,
                effects.journal_id,
                root,
                staged,
                fence.guard,
            )

            def exact_bundle():
                return delivery.preboot_bundle(
                    intent,
                    staged.capsule,
                    profile=guest_profile,
                    enrollment_id=fence.enrollment,
                    command_key_id=command_key_id,
                    observation_key_id=observation_key_id,
                    authority_check=fence.guard,
                    expected_snapshot_digest=successor.digest,
                    unclaimed_only=partition is not None,
                )

            bundle = exact_bundle()
            if partition is not None:

                def guard_seal():
                    if exact_bundle() != bundle:
                        refuse()

                sealed = seal_assigned_guest_partition(
                    root,
                    partition.release,
                    partition.path,
                    layout=partition.layout,
                    layout_digest=partition.layout_digest,
                    bundle_digest=sha256(bundle).hexdigest(),
                    template_digest=partition.template_digest,
                    authority_check=guard_seal,
                )
        return ProtectedSuccessor(successor, staged, intent, bundle, sealed)


def _verify_settlement_off(fence, attachment):
    fence.guard()
    off = fence.containment.verify_off(fence.actor, fence.request, fence.approval)
    if off.binding != attachment.registration.binding:
        refuse()
    fence.guard()


def _recover_detachment(context, fence, attachment, measured):
    effects = fence.delivery
    _verify_settlement_off(fence, attachment)
    state = effects.detachment_state(attachment, expected_snapshot=measured)
    if state == "settled":
        return
    media = context.media_delivery(effects, attachment)
    capsule = reopen_source_capsule(media.root, attachment, authority_check=fence.guard)
    plan = measured.intent.plan
    limits = {
        "image_digest": attachment.image_digest,
        "image_byte_count": attachment.image_byte_count,
    }
    if state == "inspect":
        media.reconcile(effects.detach_intent(attachment), capsule, plan)
        return
    with pinned_source_media(
        media.root, attachment.registration, capsule, plan, authority_check=media.guard, **limits
    ):
        media.detach(
            attachment.registration,
            capsule,
            plan,
            expected_snapshot_digest=measured.digest,
            **limits,
        )


def _advance_settled_gate(fence, attachment, measured):
    delivery = fence.delivery

    def settled(snapshot):
        if snapshot != measured:
            refuse()
        delivery.require_detached(attachment)
        _verify_settlement_off(fence, attachment)

    # The journal skips the settlement callback when the successor already exists.
    if measured.state == "finalized" or measured.steps[-1].state in {"intended", "started"}:
        settled(measured)
    return delivery.service.begin_next_gate(
        delivery.actor,
        delivery.workspace_id,
        delivery.request,
        delivery.journal_id,
        expected_snapshot=measured,
        require_settled=settled,
    )


def _protected_boundary(delivery, attachment, enrollment, *, additional_check):
    """Pair a guest command proof with a current observation of its enrolled VM."""
    if additional_check is not None and not callable(additional_check):
        refuse()
    registration = attachment.registration
    native_binding = registration.binding

    def verify(command):
        if type(command) is not GuestCommandBinding or (
            command.vm_id,
            command.enrollment_id,
            command.owner,
            command.journal_id,
            command.capsule_digest,
            command.execution_plan_hash,
        ) != (
            native_binding.vm_id,
            enrollment.enrollmentId,
            registration.owner,
            attachment.validation_journal_id,
            attachment.capsule_digest,
            attachment.execution_plan_hash,
        ):
            refuse()
        observed = delivery.adapter.inspect(native_binding)
        if (
            observed.binding != native_binding
            or observed.state != "running"
            or observed.connected_network_adapters
            or observed.checkpoint_count
            or observed.dynamic_memory
            or observed.automatic_start != "nothing"
            or observed.cpu_count != enrollment.cpuCount
            or observed.memory_startup_bytes != enrollment.memoryBytes
            or not 0 < observed.memory_assigned_bytes <= enrollment.memoryBytes
        ):
            refuse()
        if additional_check is not None:
            additional_check(command)

    return verify


def _monitor(pipe, ready, encoded, reopen):
    # Only a trusted deployment function and a non-secret claim cross spawn.
    # The child reopens the native DB and protected credentials independently.
    try:
        with pipe:
            claim = GuestBootClaim.model_validate_json(encoded)
            with reopen(claim) as context:
                if type(context) is not MaintenanceWatchContext:
                    refuse()

                def monitor():
                    fence, intent, capsule = context.reopen(claim)
                    watch_boot(pipe, fence, intent, capsule, claim, ready=ready)

                with_supervised_source(context.containment.journal, monitor)
    except BaseException:
        # Never expose deployment paths, authorization context or credentials.
        raise SystemExit(1) from None


def _require_maintenance_entry(reopen):
    if (
        type(reopen) is not FunctionType
        or reopen.__closure__
        or reopen.__qualname__ != reopen.__name__
        or not reopen.__module__
        or reopen.__module__ == "__main__"
        or getattr(sys.modules.get(reopen.__module__), reopen.__name__, None) is not reopen
    ):
        refuse()


def _standby_monitor(pipe, prepared, ready):
    """Open the independent controller before the short stop window starts."""
    try:
        with pipe, open_protected_controller() as (_, profile, context):
            if profile.supervised is None or type(context) is not MaintenanceWatchContext:
                refuse()

            def monitor():
                context.authority_check()
                prepared.set()
                # No authority or VM operation exists in this waiting state.
                try:
                    if not pipe.poll(300):
                        return
                    encoded = pipe.recv_bytes(8192)
                except (EOFError, BrokenPipeError):
                    return
                if encoded == b"":
                    return
                claim = GuestBootClaim.model_validate_json(encoded)
                fence, intent, capsule = context.reopen(claim)
                watch_boot(pipe, fence, intent, capsule, claim, ready=ready)

            with_supervised_source(context.containment.journal, monitor)
    except BaseException:
        raise SystemExit(1) from None


@dataclass
class _Standby:
    process: object
    pipe: object
    prepared: object
    ready: object
    used: bool = False

    def wait(self):
        end = monotonic() + 180
        while not self.prepared.wait(0.25):
            if not self.process.is_alive() or monotonic() >= end:
                refuse()
        if self.used or not self.process.is_alive():
            refuse()


_standby = ContextVar("supervised_watchdog", default=None)


def _close_monitor(parent, process):
    parent.close()
    # Closing the pipe signals a stop. Never terminate a containment process.
    if process.is_alive():
        process.join(20)
    if process.exitcode is None:
        refuse()
    code = process.exitcode
    process.close()
    if code:
        refuse()


@contextmanager
def prepare_supervised_monitor():
    """Both processes take their own read pins before the stop lease is consumed."""
    if os.name != "nt" or not sys.flags.isolated or _standby.get() is not None:
        refuse()
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=True)
    with parent, child:
        prepared, ready = ctx.Event(), ctx.Event()
        process = ctx.Process(target=_standby_monitor, args=(child, prepared, ready), daemon=False)
        process.start()
        child.close()
        standby = _Standby(process, parent, prepared, ready)
        token = _standby.set(standby)
        try:
            yield standby
        finally:
            _standby.reset(token)
            if not standby.used:
                try:
                    parent.send_bytes(b"")
                except (BrokenPipeError, EOFError, OSError):
                    pass
                _close_monitor(parent, process)


@contextmanager
def _connected_monitor(parent, process, ready, claim, *, send_claim):
    try:
        if send_claim:
            parent.send_bytes(claim.model_dump_json().encode("utf-8"))
        client = CutoffClient(parent, process.pid, claim)
        client.monitor = process
        seconds = min(20, (claim.deadline - datetime.now(UTC)).total_seconds())
        end = monotonic() + seconds
        while True:
            remaining = end - monotonic()
            if remaining <= 0 or not process.is_alive():
                refuse()
            if ready.wait(min(0.25, remaining)):
                break
        if not process.is_alive():
            refuse()
        client.check(claim)
        yield client
    finally:
        _close_monitor(parent, process)


@contextmanager
def _watchdog(claim, reopen):
    if os.name != "nt" or type(claim) is not GuestBootClaim:
        refuse()
    _require_maintenance_entry(reopen)
    standby = _standby.get()
    if standby is not None:
        if type(standby) is not _Standby or reopen is not reopen_protected_maintenance:
            refuse()
        standby.wait()
        standby.used = True
        with _connected_monitor(
            standby.pipe, standby.process, standby.ready, claim, send_claim=True
        ) as client:
            yield client
        return
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=True)
    with parent, child:
        ready = ctx.Event()
        process = ctx.Process(
            target=_monitor, args=(child, ready, claim.model_dump_json(), reopen), daemon=False
        )
        process.start()
        child.close()
        with _connected_monitor(parent, process, ready, claim, send_claim=False) as client:
            yield client


def _preflight(
    fence,
    delivery,
    registration,
    registry_root,
    enrollment_digest,
    start_script_digest,
    reopen_maintenance,
):
    if (
        os.name != "nt"
        or not sys.flags.isolated
        or type(fence) is not GuestBootFence
        or type(delivery) is not NativeMediaDelivery
        or type(registration) is not StorageRegistration
        or delivery.effects is not fence.delivery
    ):
        refuse()
    _require_maintenance_entry(reopen_maintenance)
    fence.guard()
    activation_scope = {}
    if reopen_maintenance is reopen_protected_maintenance:
        activation_scope["storage_digest"] = preflight_protected_maintenance(
            registry_root=registry_root,
            enrollment_digest=enrollment_digest,
            fence=fence,
            registration=registration,
        )
    from app.operating_hyperv import require_operating_hyperv

    journal = fence.delivery.service

    def check():
        with journal.repository.leases._write() as session:
            journal._fence(
                fence.delivery.actor,
                fence.delivery.workspace_id,
                fence.delivery.request,
                session,
                advancing=True,
            )
            require_operating_hyperv(
                journal,
                session,
                fence.delivery.request,
                registration.binding,
                enrollment_sha256=enrollment_digest,
            )

    fence.delivery.with_source(check)
    verify_protected_start(
        registry_root,
        enrollment_digest,
        registration,
        fence.enrollment,
        fence.activation,
        start_script_digest,
        **activation_scope,
    )
    fence.guard()


def run_protected_gate(
    fence,
    delivery,
    intent,
    capsule,
    *,
    registry_root,
    enrollment_digest,
    start_script_digest,
    reopen_maintenance,
    boot_key_provider,
    command_key_id,
    command_key_provider,
    observation_key_id,
    boundary_check,
    collector,
):
    """Inside enrolled_source_session, after independent deployment and stop approval."""
    _preflight(
        fence,
        delivery,
        getattr(intent, "registration", None),
        registry_root,
        enrollment_digest,
        start_script_digest,
        reopen_maintenance,
    )
    claim = fence.claim(intent, capsule)
    with _watchdog(claim, reopen_maintenance) as cutoff:
        with fence.running_gate(
            delivery,
            intent,
            capsule,
            registry_root=registry_root,
            enrollment_digest=enrollment_digest,
            start_script_digest=start_script_digest,
            claim=claim,
            cutoff=cutoff,
        ) as active:
            if active != claim:
                refuse()
            snapshot = fence.delivery.exchange_started_gate(
                intent,
                capsule,
                boot_fence=fence,
                boot_claim=claim,
                cutoff=cutoff,
                boot_key_provider=boot_key_provider,
                command_key_id=command_key_id,
                command_key_provider=command_key_provider,
                observation_key_id=observation_key_id,
                boundary_check=boundary_check,
                authority_check=fence.guard,
                collector=collector,
            )
    # A monitor exit or a pipe message can never serve as execution evidence.
    current = fence.measured(intent, claim)
    if current != snapshot:
        refuse()
    return current


def run_enrolled_protected_gate(
    fence,
    delivery,
    registration,
    capsule,
    *,
    registry_root,
    enrollment_digest,
    start_script_digest,
    image_digest,
    image_byte_count,
    reopen_maintenance=reopen_protected_maintenance,
    release,
    command_key_id,
    observation_key_id,
    boundary_check,
    collector_id,
    receipt_key_id,
    receipt_key_provider,
    attachment=None,
    recover_attachment=False,
):
    """Run one authorized gate from immutable source custody through verified detach."""
    if type(delivery) is MaintenanceWatchContext:
        if type(fence) is not GuestBootFence or fence.containment is not delivery.containment:
            refuse()
        if (
            type(attachment) is not NativeDeliveryIntent
            or attachment.registration != registration
            or attachment.capsule_digest != capsule.capsule_digest
            or (attachment.image_digest, attachment.image_byte_count)
            != (image_digest, image_byte_count)
        ):
            refuse()
        delivery = delivery.media_delivery(fence.delivery, attachment)
        enrollment = read_maintenance_enrollment(
            registry_root, enrollment_digest, registration.binding, fence.enrollment
        )
        boundary_check = _protected_boundary(
            delivery, attachment, enrollment, additional_check=boundary_check
        )
    _preflight(
        fence,
        delivery,
        registration,
        registry_root,
        enrollment_digest,
        start_script_digest,
        reopen_maintenance,
    )
    ids = (command_key_id, observation_key_id, receipt_key_id)
    if (
        any(not isinstance(key_id, str) or not key_id for key_id in ids)
        or len(set(ids)) != 3
        or not callable(receipt_key_provider)
        or not callable(boundary_check)
    ):
        refuse()
    keys = load_staged_guest_channel_keys(registry_root, release, authority_check=fence.guard)
    receipt_key = receipt_key_provider()
    if (
        type(receipt_key) is not bytes
        or not 32 <= len(receipt_key) <= 64
        or not any(receipt_key)
        or receipt_key in (keys.boot, keys.command, keys.observation)
    ):
        refuse()
    fence.guard()
    collector = GuestEvidenceCollector(
        collector_id=collector_id,
        key_id=receipt_key_id,
        key_provider=receipt_key_provider,
        guest_keys={(fence.enrollment, observation_key_id): keys.observation},
        boundary_check=boundary_check,
        authority_check=fence.guard,
    )

    def guard_attachment_recovery(intent):
        fence.require_unclaimed_attachment(intent, capsule)

    recovery_options = (
        {"attachment_recovery_guard": guard_attachment_recovery} if recover_attachment else {}
    )
    with enrolled_source_session(
        registry_root,
        enrollment_digest,
        delivery,
        registration,
        capsule,
        capsule.execution_plan,
        image_digest=image_digest,
        image_byte_count=image_byte_count,
        authority_check=fence.guard,
        **recovery_options,
    ) as (enrollment, intent):
        if enrollment != fence.enrollment:
            refuse()
        measured = run_protected_gate(
            fence,
            delivery,
            intent,
            capsule,
            registry_root=registry_root,
            enrollment_digest=enrollment_digest,
            start_script_digest=start_script_digest,
            reopen_maintenance=reopen_maintenance,
            boot_key_provider=lambda: keys.boot,
            command_key_id=command_key_id,
            command_key_provider=lambda: keys.command,
            observation_key_id=observation_key_id,
            boundary_check=boundary_check,
            collector=collector,
        )
    fence.delivery.require_detached(intent)
    return measured

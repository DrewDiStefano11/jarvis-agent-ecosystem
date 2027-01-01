"""Read a protected offline VM registration. Never creates keys, starts or admits work."""

import json
import os
import re
from contextlib import ExitStack, contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.core.errors import DomainError
from app.models.development_validation import Contract, Digest
from app.models.hyper_v_control import HyperVBinding
from app.models.validation_cleanup import RegisteredValidationVm
from app.self_build.git_image import pinned_image
from app.tool_execution.filesystem import open_directory, open_file, read_bytes
from app.validation_runner.cleanup import private_acl
from app.validation_runner.guest_channel import _object
from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport, refuse

_REGISTRY = "controller-enrollment-v1.json"
_ACTIVATION = "controller-activation-v1.json"
_START = "start-enrolled-guest.ps1"
_RECORDS = frozenset(
    {
        "plan.json",
        "receipt.json",
        "inspection.json",
        "hyper-v-validation-control.ps1",
        "provision-validation-vm.ps1",
        *(f"probe-{kind}-v{i}.json" for kind in ("attempt", "report") for i in range(1, 6)),
    }
)


class OfflineVm(Contract):
    schemaVersion: Literal["1.0"]
    enrollmentId: str = Field(pattern="^guest-[a-f0-9]{32}$")
    role: Literal["offline-validation"]
    hostMachineGuid: UUID
    vmId: UUID
    vmName: str = Field(pattern="^jarvis-validation-[a-f0-9]{32}$")
    ownershipDigest: Digest
    parentSha256: Digest
    childSha256: Digest
    cpuCount: int = Field(strict=True, ge=1, le=4)
    memoryBytes: int = Field(strict=True, ge=2147483648, le=8589934592)
    diskBytes: int = Field(strict=True, ge=1073741824, le=68719476736)
    records: dict[str, Digest]
    registeredUtc: datetime
    executionEnabled: Literal[False]
    automaticStartEnabled: Literal[False]
    productionKeysEnrolled: Literal[False]
    additionalSpendingCents: Literal[0]


def _decode(raw, expected, binding):
    if sha256(raw).hexdigest() != expected:
        refuse("HYPERV_ENROLLMENT_CHANGED")
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    entry = OfflineVm.model_validate(data)
    if (
        entry.registeredUtc.utcoffset() is None
        or entry.records.keys() != _RECORDS
        or not entry.vmId.int
        or not entry.hostMachineGuid.int
        or any(
            data[k] is not False
            for k in ("executionEnabled", "automaticStartEnabled", "productionKeysEnrolled")
        )
        or type(data["additionalSpendingCents"]) is not int
        or (entry.hostMachineGuid, entry.vmId, entry.ownershipDigest)
        != (binding.host_machine_guid, binding.vm_id, binding.ownership_digest)
    ):
        refuse("HYPERV_ENROLLMENT_CHANGED")
    return entry


def _verify_creation(entry, plan, receipt):
    if (
        plan["hostMachineGuid"] != str(entry.hostMachineGuid)
        or plan["ownershipDigest"] != entry.ownershipDigest
        or plan["vmName"] != entry.vmName
        or plan["imageSha256"] != entry.parentSha256
        or plan["existingImageLicenseConfirmed"] is not True
        or any(
            type(plan[k]) is not int or plan[k] != getattr(entry, k)
            for k in ("cpuCount", "memoryBytes", "diskBytes", "additionalSpendingCents")
        )
        or receipt["vmId"] != str(entry.vmId)
        or receipt["ownershipDigest"] != entry.ownershipDigest
        or receipt["state"] != "off"
        or receipt["executionEnabled"] is not False
    ):
        refuse("HYPERV_ENROLLMENT_CHANGED")


def _check_activation(
    raw, expected_digest, enrollment_digest, enrollment, *, storage_digest=None, versioned=False
):
    if sha256(raw).hexdigest() != expected_digest:
        refuse("HYPERV_ACTIVATION_UNAVAILABLE")
    entry = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    if not isinstance(entry, dict):
        refuse("HYPERV_ACTIVATION_UNAVAILABLE")
    service_digest = entry.get("serviceDiskSha256")
    if (
        entry.get("enrollmentSha256") != enrollment_digest
        or entry.get("enrollmentId") != enrollment.enrollmentId
        or entry.get("role") != "protected-validation"
        or entry.get("executionEnabled") is not True
        or type(entry.get("additionalSpendingCents")) is not int
        or entry["additionalSpendingCents"] != 0
        or not isinstance(service_digest, str)
        or not re.fullmatch("[a-f0-9]{64}", service_digest)
        or service_digest == enrollment.childSha256
        or (storage_digest is not None and entry.get("storageSha256") != storage_digest)
    ):
        refuse("HYPERV_ACTIVATION_UNAVAILABLE")
    if "serviceDiskLocation" in entry and (
        not versioned
        or entry["serviceDiskLocation"] not in ("protected-root-v1", "isolated-disk-v1")
    ):
        refuse("HYPERV_ACTIVATION_UNAVAILABLE")
    registered_storage = entry.get("storageSha256")
    if versioned and (
        not isinstance(registered_storage, str)
        or not re.fullmatch("[a-f0-9]{64}", registered_storage)
        or entry.get("serviceDiskName") != f"service-{registered_storage}.vhdx"
    ):
        refuse("HYPERV_ACTIVATION_UNAVAILABLE")


def verify_protected_start(
    root,
    enrollment_digest,
    registration,
    enrollment_id,
    activation_digest,
    start_script_digest,
    *,
    storage_digest=None,
):
    """Check protected deployment records before consuming a boot claim."""
    if os.name != "nt":
        refuse("HYPERV_PLATFORM_UNAVAILABLE")
    root = Path(root)
    if (
        not root.is_absolute()
        or root.drive.startswith("\\\\")
        or ".." in root.parts
        or not isinstance(activation_digest, str)
        or not re.fullmatch("[a-f0-9]{64}", activation_digest)
    ):
        refuse("HYPERV_NATIVE_CONFIGURATION_INVALID")

    try:
        with ExitStack() as stack:
            directory = open_directory(stack, root, internal=True)

            def read_record(name):
                fd = stack.enter_context(open_file(directory, name, os.O_RDONLY, internal=True))
                private_acl(fd, "S-1-5-32-544")
                return read_bytes(fd, 65536)

            enrollment = _decode(read_record(_REGISTRY), enrollment_digest, registration.binding)
            if enrollment.enrollmentId != enrollment_id:
                refuse("HYPERV_ACTIVATION_UNAVAILABLE")
            versioned = True
            try:
                raw = read_record(f"controller-activation-{activation_digest}.json")
            except FileNotFoundError:
                raw = read_record(_ACTIVATION)
                versioned = False
            _check_activation(
                raw,
                activation_digest,
                enrollment_digest,
                enrollment,
                storage_digest=storage_digest,
                versioned=versioned,
            )
            with pinned_image(root / _START, start_script_digest):
                pass
    except (OSError, ValueError, TypeError, KeyError, RecursionError, DomainError):
        # Report only the preflight outcome, without private file or record details.
        refuse("HYPERV_ACTIVATION_UNAVAILABLE")


def read_maintenance_enrollment(root, expected_digest, binding, enrollment_id):
    """Bind maintenance to the original enrollment independently of activation."""
    with _pinned_registry_record(root, _REGISTRY, expected_digest) as raw:
        try:
            enrolled = _decode(raw, expected_digest, binding)
        except (ValueError, TypeError, KeyError, RecursionError):
            refuse("HYPERV_ENROLLMENT_CHANGED")
        if enrolled.enrollmentId != enrollment_id:
            refuse("HYPERV_ENROLLMENT_CHANGED")
        return enrolled


@contextmanager
def pinned_storage_registration(root, expected_digest):
    """Read the original, independently pinned VM/source-allocation registration."""
    if not isinstance(expected_digest, str) or not re.fullmatch(r"[a-f0-9]{64}", expected_digest):
        refuse("HYPERV_NATIVE_CONFIGURATION_INVALID")
    name = f"controller-storage-{expected_digest}.json"
    with _pinned_registry_record(root, name, expected_digest) as raw:
        try:
            record = RegisteredValidationVm.model_validate(
                json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
            )
        except (ValueError, TypeError, RecursionError):
            refuse("HYPERV_STORAGE_REGISTRATION_CHANGED")
        yield record


@contextmanager
def _pinned_registry_record(root, name, expected_digest):
    root = Path(root)
    if (
        os.name != "nt"
        or not root.is_absolute()
        or root.drive.startswith("\\\\")
        or ".." in root.parts
    ):
        refuse("HYPERV_NATIVE_CONFIGURATION_INVALID")
    error = (
        "HYPERV_ENROLLMENT_CHANGED" if name == _REGISTRY else "HYPERV_STORAGE_REGISTRATION_CHANGED"
    )
    with ExitStack() as stack:
        try:
            directory = open_directory(stack, root, internal=True)
            stack.enter_context(pinned_image(root / name, expected_digest))
            fd = stack.enter_context(open_file(directory, name, os.O_RDONLY, internal=True))
            private_acl(fd, "S-1-5-32-544")
            raw = read_bytes(fd, 65536)
            if sha256(raw).hexdigest() != expected_digest:
                refuse(error)
        except (OSError, ValueError, TypeError, RecursionError, DomainError):
            refuse(error)
        yield raw


@contextmanager
def pinned_offline_vm(root, expected_sha256, registration, adapter, *, authority_check):
    """Arguments come from protected service configuration and original native registration."""
    if (
        os.name != "nt"
        or type(adapter) is not NativeHyperVAdapter
        or type(adapter.transport) is not NativeHyperVTransport
    ):
        refuse("HYPERV_NATIVE_CONFIGURATION_INVALID")
    authority_check()
    root = Path(root)
    if not root.is_absolute() or root.drive.startswith("\\\\") or ".." in root.parts:
        refuse("HYPERV_NATIVE_CONFIGURATION_INVALID")
    binding = HyperVBinding.model_validate(registration.binding.model_dump(mode="json"))
    with ExitStack() as stack:
        try:
            directory = open_directory(stack, root, internal=True)

            def read(name, expected, private=False):
                authority_check()
                stack.enter_context(pinned_image(root / name, expected))
                fd = stack.enter_context(open_file(directory, name, os.O_RDONLY, internal=True))
                if private:
                    private_acl(fd, "S-1-5-32-544")
                raw = read_bytes(fd, 65536)
                if sha256(raw).hexdigest() != expected:
                    refuse("HYPERV_ENROLLMENT_CHANGED")
                return raw

            entry = _decode(read(_REGISTRY, expected_sha256, True), expected_sha256, binding)
            if (
                adapter.transport.script != root / "hyper-v-validation-control.ps1"
                or adapter.transport.script_digest
                != entry.records["hyper-v-validation-control.ps1"]
            ):
                refuse("HYPERV_NATIVE_CONFIGURATION_INVALID")
            records = {name: read(name, entry.records[name]) for name in sorted(_RECORDS)}
            plan, receipt = (
                json.loads(records[k].decode("utf-8-sig"), object_pairs_hook=_object)
                for k in ("plan.json", "receipt.json")
            )
            _verify_creation(entry, plan, receipt)
            if Path(plan["storageRoot"]) != root or Path(plan["imagePath"]) != root / "noble.vhdx":
                refuse("HYPERV_ENROLLMENT_CHANGED")
        except (OSError, ValueError, TypeError, KeyError, RecursionError):
            refuse("HYPERV_ENROLLMENT_CHANGED")
        observed = adapter.inspect(binding)
        if (
            observed.state != "off"
            or observed.memory_startup_bytes != entry.memoryBytes
            or observed.cpu_count != entry.cpuCount
            or observed.checkpoint_count
            or observed.dynamic_memory
            or observed.connected_network_adapters
            or observed.automatic_start != "nothing"
        ):
            refuse("HYPERV_OWNER_MISMATCH")
        authority_check()
        yield entry.enrollmentId
        authority_check()


@contextmanager
def enrolled_source_session(
    registry_root,
    expected_sha256,
    delivery,
    registration,
    capsule,
    plan,
    *,
    image_digest,
    image_byte_count,
    authority_check,
    attachment_recovery_guard=None,
):
    """Hold original enrollment and immutable source for an entire bounded session.

    An exception after attachment retains the durable claim for maintenance.
    No automatic second start, detach on uncertainty, or allocation release.
    """
    from app.validation_journal.native_delivery import NativeDeliveryJournal
    from app.validation_runner.media import NativeMediaDelivery, pinned_source_media

    if (
        type(delivery) is not NativeMediaDelivery
        or type(delivery.effects) is not NativeDeliveryJournal
    ):
        refuse("HYPERV_NATIVE_CONFIGURATION_INVALID")
    adapter = delivery.adapter
    limits = dict(image_digest=image_digest, image_byte_count=image_byte_count)

    def guard():
        authority_check()
        delivery.guard(delivery.root, registration, capsule, plan)

    with pinned_offline_vm(
        registry_root, expected_sha256, registration, adapter, authority_check=guard
    ) as enrollment:
        intent = delivery.effects.prepare(
            registration, capsule, plan, "attach_media", image_digest, image_byte_count
        )
        with pinned_source_media(
            delivery.root, registration, capsule, plan, authority_check=delivery.guard, **limits
        ):
            guard()
            if attachment_recovery_guard is None:
                delivery.attach(registration, capsule, plan, **limits)
            else:
                attachment_recovery_guard(intent)
                delivery.reconcile(intent, capsule, plan)
            guard()
            yield enrollment, intent
            guard()
            if adapter.inspect(registration.binding).state != "off":
                refuse("HYPERV_STOP_REQUIRED")
            delivery.detach(registration, capsule, plan, **limits)
            guard()

"""Read a protected offline VM registration. Never creates keys, starts or admits work."""

import json
import os
from contextlib import ExitStack, contextmanager
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from typing import Literal
from uuid import UUID

from pydantic import Field

from app.models.development_validation import Contract, Digest
from app.models.hyper_v_control import HyperVBinding
from app.self_build.git_image import pinned_image
from app.tool_execution.filesystem import open_directory, open_file, read_bytes
from app.validation_runner.cleanup import private_acl
from app.validation_runner.guest_channel import _object
from app.validation_runner.hyper_v import NativeHyperVAdapter, NativeHyperVTransport, refuse

_REGISTRY = "controller-enrollment-v1.json"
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
            delivery.attach(registration, capsule, plan, **limits)
            guard()
            yield enrollment, intent
            guard()
            if adapter.inspect(registration.binding).state != "off":
                refuse("HYPERV_STOP_REQUIRED")
            delivery.detach(registration, capsule, plan, **limits)
            guard()

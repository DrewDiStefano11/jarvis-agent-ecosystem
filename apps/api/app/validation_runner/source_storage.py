"""Stage one authorized gate's source in protected Windows storage."""

import ctypes
import os
import sys
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path

from app.core.errors import DomainError
from app.models.hyper_v_control import HyperVBinding
from app.models.validation_cleanup import (
    OwnedStorageEntry,
    RegisteredValidationVm,
    StorageIdentity,
    StorageRegistration,
)
from app.models.validation_isolation import SourceCapsule
from app.operating_hyperv import require_operating_hyperv
from app.tool_execution.filesystem import windows_directory, windows_final_path
from app.validation_journal.native_delivery import NativeDeliveryJournal
from app.validation_runner.cleanup import (
    ADMINISTRATORS,
    deletion_handle,
    private_acl,
    private_windows_acl,
    vm_reader,
)
from app.validation_runner.guest_registry import (
    pinned_storage_registration,
    read_maintenance_enrollment,
)
from app.validation_runner.media import build_source_media, pinned_source_media
from app.validation_runner.source_transfer import NativeValidationTransfer


def refuse():
    raise DomainError(
        "NATIVE_SOURCE_STORAGE_UNAVAILABLE",
        "Protected source storage could not be staged or requires reconciliation.",
        409,
    ) from None


@dataclass(frozen=True, slots=True)
class StagedSource:
    registration: RegisteredValidationVm
    registration_digest: str
    capsule: SourceCapsule
    image_digest: str
    image_byte_count: int


def stage_native_source(
    transfer,
    actor,
    workspace_id,
    request,
    journal_id,
    *,
    storage_root,
    registry_root,
    enrollment_digest,
    enrollment_id,
    binding,
    authority_check,
    resume_registration_digest=None,
    expected_snapshot_digest=None,
):
    """Stage source or recover an independently pinned allocation without VM effects."""
    if (
        os.name != "nt"
        or not sys.flags.isolated
        or type(transfer) is not NativeValidationTransfer
        or type(binding) is not HyperVBinding
        or not callable(authority_check)
    ):
        refuse()
    registry_root, storage_root = Path(registry_root), Path(storage_root)
    for root in (registry_root, storage_root):
        if not root.is_absolute() or root.drive.startswith("\\\\") or ".." in root.parts:
            refuse()
    if registry_root == storage_root or storage_root == Path(storage_root.anchor):
        refuse()
    authority_check()
    read_maintenance_enrollment(registry_root, enrollment_digest, binding, enrollment_id)
    journal = transfer.journal
    capsule, payload = transfer.freeze(actor, workspace_id, request, journal_id)
    snapshot = journal.read(actor, workspace_id, journal_id)
    if (
        (expected_snapshot_digest is not None and snapshot.digest != expected_snapshot_digest)
        or snapshot.intent.owner != capsule.owner
        or snapshot.intent.plan != capsule.execution_plan
        or not snapshot.steps
        or snapshot.steps[-1].state != "started"
        or snapshot.steps[-1].gate == "repository_integrity"
    ):
        refuse()
    binding = HyperVBinding.model_validate(
        {**binding.model_dump(), "capsule_digest": capsule.capsule_digest}
    )

    medium = build_source_media(capsule, payload, authority_check=authority_check)

    def guard():
        authority_check()
        journal.acknowledge(actor, workspace_id, request, snapshot)
        # Acknowledging the original checkpoint can block. Only a fresh
        # progress check may authorize the next allocation or write.
        with journal.repository.leases._write() as session:
            journal._fence(
                actor, workspace_id, request, session, advancing=resume_registration_digest is None
            )
            require_operating_hyperv(
                journal,
                session,
                request,
                binding,
                enrollment_sha256=enrollment_digest,
                image_byte_count=len(medium),
            )

    def stage():
        guard()
        if resume_registration_digest is None:
            return _stage_files(
                storage_root,
                registry_root,
                binding,
                journal_id,
                capsule,
                medium,
                ADMINISTRATORS,
                guard,
                started_digest=snapshot.digest,
                **(
                    {"supervised": True}
                    if getattr(journal.app.state, "supervised_validation", None) is not None
                    else {}
                ),
            )
        else:
            return _reopen_staged_files(
                storage_root,
                registry_root,
                binding,
                journal_id,
                capsule,
                medium,
                guard,
                started_digest=snapshot.digest,
                registration_digest=resume_registration_digest,
            )

    try:
        staged = journal.with_queued_source(actor, workspace_id, request, stage)
    except (OSError, ValueError):
        refuse()

    delivery = staged_source_delivery(
        journal, actor, workspace_id, request, journal_id, registry_root, staged, authority_check
    )
    intent = delivery.prepare(
        staged.registration.registration,
        capsule,
        snapshot.intent.plan,
        "attach_media",
        staged.image_digest,
        staged.image_byte_count,
        expected_snapshot_digest=snapshot.digest,
    )
    return staged, intent


def staged_source_delivery(
    journal, actor, workspace_id, request, journal_id, registry_root, staged, authority_check
):
    """Bind the delivery service to the exact independently pinned successor storage record."""

    def verify_registration(registration, _session):
        authority_check()
        with pinned_storage_registration(registry_root, staged.registration_digest) as original:
            if original != staged.registration or original.registration != registration:
                refuse()

    return NativeDeliveryJournal(
        journal,
        actor,
        workspace_id,
        request,
        journal_id,
        native_identity_verifier=verify_registration,
    )


def _allocation_name(started_digest):
    return "jarvis-validation-" + started_digest[:32]


def _reopen_staged_files(
    storage_root,
    registry_root,
    binding,
    journal_id,
    capsule,
    medium,
    guard,
    *,
    started_digest,
    registration_digest,
):
    image_digest = sha256(medium).hexdigest()
    with pinned_storage_registration(registry_root, registration_digest) as record:
        registration = record.registration
        if (
            record.journal_id != journal_id
            or registration.binding != binding
            or registration.owner != capsule.owner
            or registration.journal_digest != capsule.journal_digest
            or registration.allocation_name != _allocation_name(started_digest)
            or registration.service_sid != ADMINISTRATORS
        ):
            refuse()
        with pinned_source_media(
            storage_root,
            registration,
            capsule,
            capsule.execution_plan,
            image_digest=image_digest,
            image_byte_count=len(medium),
            authority_check=lambda *_: guard(),
        ):
            return StagedSource(record, registration_digest, capsule, image_digest, len(medium))


def _stage_files(
    storage_root,
    registry_root,
    binding,
    journal_id,
    capsule,
    medium,
    sid,
    guard,
    *,
    started_digest,
    supervised=False,
):
    # All gates bind the same source origin; each started checkpoint owns one allocation.
    # Without the independent storage pin, retries cannot adopt an existing allocation.
    if supervised and sid != ADMINISTRATORS:
        refuse()
    name = _allocation_name(started_digest)
    image_digest = sha256(medium).hexdigest()
    allocation = storage_root / name
    image = allocation / "source.iso"
    with ExitStack() as stack:
        for root in (registry_root, storage_root):
            for ancestor in (*reversed(root.parents), root):
                handle = stack.enter_context(windows_directory(ancestor, internal=True))
            private_windows_acl(handle, sid)
        root_id = _identity(storage_root.stat(follow_symlinks=False))
        create_directory, create_file, security, kernel = stack.enter_context(
            _private_creation(sid)
        )
        guard()
        if not create_directory(str(allocation), ctypes.byref(security)):
            raise ctypes.WinError(ctypes.get_last_error())
        handle = stack.enter_context(windows_directory(allocation, internal=True))
        private_windows_acl(handle, sid)
        allocation_id = _identity(allocation.stat(follow_symlinks=False))
        media_vm = binding.vm_id if supervised else None
        # Each native function is typed to its own SECURITY_ATTRIBUTES.
        # Keep the VM-readable image and the host-only receipt pairs intact.
        media_create, media_security, media_kernel = create_file, security, kernel
        if supervised:
            _, media_create, media_security, media_kernel = stack.enter_context(
                _private_creation(sid, media_vm=media_vm)
            )
        image_id = _write_new(
            image,
            medium,
            image_digest,
            sid,
            media_create,
            media_security,
            media_kernel,
            guard,
            media_vm=media_vm,
        )
        registration = StorageRegistration(
            binding=binding,
            owner=capsule.owner,
            journal_digest=capsule.journal_digest,
            dedicated_root_identity=root_id,
            allocation_identity=allocation_id,
            allocation_name=name,
            service_sid=sid,
            entries=(OwnedStorageEntry(path=image.name, kind="file", identity=image_id),),
        )
        # Reopen through the exact consumer checks before publishing the record.
        for path, identity, directory in (
            (storage_root, root_id, True),
            (allocation, allocation_id, True),
            (image, image_id, False),
        ):
            stack.enter_context(
                deletion_handle(
                    path,
                    identity,
                    directory=directory,
                    service_sid=sid,
                    deletable=False,
                    media_vm=None if directory else media_vm,
                )
            )
        record = RegisteredValidationVm(registration=registration, journal_id=journal_id)
        raw = record.model_dump_json().encode("utf-8")
        registration_digest = sha256(raw).hexdigest()
        _write_new(
            registry_root / f"controller-storage-{registration_digest}.json",
            raw,
            registration_digest,
            sid,
            create_file,
            security,
            kernel,
            guard,
        )
        guard()
    return StagedSource(record, registration_digest, capsule, image_digest, len(medium))


def _identity(info):
    return StorageIdentity(volume_id=info.st_dev, file_id=info.st_ino)


@contextmanager
def _private_creation(sid, *, media_vm=None):
    from ctypes import wintypes

    class SecurityAttributes(ctypes.Structure):
        _fields_ = (
            ("length", wintypes.DWORD),
            ("descriptor", ctypes.c_void_p),
            ("inherit_handle", wintypes.BOOL),
        )

    advapi = ctypes.WinDLL("advapi32.dll", use_last_error=True, winmode=0x800)
    kernel = ctypes.WinDLL("kernel32.dll", use_last_error=True, winmode=0x800)
    convert = advapi.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.c_void_p,
    ]
    convert.restype = wintypes.BOOL
    kernel.LocalFree.argtypes = [ctypes.c_void_p]
    kernel.LocalFree.restype = ctypes.c_void_p
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    create_directory = kernel.CreateDirectoryW
    create_directory.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(SecurityAttributes)]
    create_directory.restype = wintypes.BOOL
    create_file = kernel.CreateFileW
    create_file.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(SecurityAttributes),
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    create_file.restype = wintypes.HANDLE
    descriptor = ctypes.c_void_p()
    if media_vm is not None and sid != ADMINISTRATORS:
        refuse()
    extra = "" if media_vm is None else f"(A;;FR;;;{vm_reader(media_vm)})"
    if not convert(
        f"O:{sid}D:P(A;;FA;;;{sid})(A;;FA;;;SY)(A;;FA;;;BA){extra}",
        1,
        ctypes.byref(descriptor),
        None,
    ):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield (
            create_directory,
            create_file,
            SecurityAttributes(ctypes.sizeof(SecurityAttributes), descriptor, False),
            kernel,
        )
    finally:
        kernel.LocalFree(descriptor)


def _write_new(
    path, content, expected_digest, sid, create_file, security, kernel, guard, *, media_vm=None
):
    guard()
    with _open_new_private_file(
        path, sid, create_file, security, kernel, media_vm=media_vm
    ) as output:
        # A delayed open must not authorize any bytes on its own.
        guard()
        output.write(content)
        output.flush()
        os.fsync(output.fileno())
        output.seek(0)
        if file_digest(output, "sha256").hexdigest() != expected_digest:
            refuse()
        return _identity(os.fstat(output.fileno()))


@contextmanager
def _open_new_private_file(path, sid, create_file, security, kernel, *, media_vm=None):
    import msvcrt

    # GENERIC_READ | GENERIC_WRITE, CREATE_NEW, FILE_FLAG_WRITE_THROUGH.
    handle = create_file(str(path), 0xC0000000, 0, ctypes.byref(security), 1, 0x80000000, None)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    except BaseException:
        kernel.CloseHandle(handle)
        raise
    with os.fdopen(fd, "w+b") as output:
        if media_vm is not None:
            if path.name != "source.iso" or sid != ADMINISTRATORS:
                refuse()
            private_acl(fd, sid, media_vm=media_vm)
        else:
            private_acl(fd, sid)
        if os.path.normcase(windows_final_path(fd)) != os.path.normcase(str(path)):
            refuse()
        yield output

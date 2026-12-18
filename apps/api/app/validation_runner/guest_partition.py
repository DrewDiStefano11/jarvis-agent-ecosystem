"""Seal a verified offline assigned guest partition in protected Windows storage."""

import json
import os
import re
import sys
from contextlib import ExitStack
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from app.core.errors import DomainError
from app.tool_execution.filesystem import Directory, open_file, windows_directory
from app.validation_runner.cleanup import private_windows_acl
from app.validation_runner.guest_channel import _object
from app.validation_runner.guest_image_slots import seal_key_slots, validate_slots
from app.validation_runner.source_storage import (
    ADMINISTRATORS,
    _open_new_private_file,
    _private_creation,
)
from app.validation_runner.windows_credential_store import load_staged_guest_channel_keys


@dataclass(frozen=True, slots=True)
class SealedGuestPartition:
    path: Path
    sha256: str
    byte_count: int


def refuse():
    raise DomainError(
        "GUEST_PARTITION_UNAVAILABLE",
        "The protected assigned partition could not be sealed.",
        409,
    ) from None


def _assigned_layout(raw, expected_digest, bundle_digest, *, template_digest=None):
    if (
        type(raw) is not bytes
        or not 1 <= len(raw) <= 8192
        or sha256(raw).hexdigest() != expected_digest
        or not isinstance(bundle_digest, str)
        or not re.fullmatch(r"[a-f0-9]{64}", bundle_digest)
    ):
        refuse()
    parsed = json.loads(raw.decode("ascii"), object_pairs_hook=_object)
    if (
        type(parsed) is not dict
        or parsed.keys()
        != {"state", "imageSha256", "imageByteCount", "offsets", "bundleSha256", "templateSha256"}
        or parsed["state"] != "assigned-reservations"
        or parsed["bundleSha256"] != bundle_digest
        or not isinstance(parsed["imageSha256"], str)
        or not re.fullmatch(r"[a-f0-9]{64}", parsed["imageSha256"])
        or not isinstance(parsed["templateSha256"], str)
        or not re.fullmatch(r"[a-f0-9]{64}", parsed["templateSha256"])
        or (template_digest is not None and parsed["templateSha256"] != template_digest)
    ):
        refuse()
    size, offsets = parsed["imageByteCount"], parsed["offsets"]
    validate_slots(offsets, size)
    if not 4096 <= size <= 8589934592:
        refuse()
    return parsed["imageSha256"], size, offsets


def seal_assigned_guest_partition(
    registry_root,
    release,
    prepared_partition,
    *,
    layout,
    layout_digest,
    bundle_digest,
    authority_check,
    template_digest=None,
):
    """Read protected keys only on Windows and write only a new protected disk copy."""
    if (
        os.name != "nt"
        or not sys.flags.isolated
        or not callable(authority_check)
        or not isinstance(release, str)
        or not re.fullmatch(r"release-[a-f0-9]{7,40}", release)
    ):
        refuse()
    registry_root, prepared = Path(registry_root), Path(prepared_partition)
    for path in (registry_root, prepared):
        if not path.is_absolute() or path.drive.startswith("\\\\") or ".." in path.parts:
            refuse()
    authority_check()
    try:
        image_digest, size, offsets = _assigned_layout(
            layout, layout_digest, bundle_digest, template_digest=template_digest
        )
        with ExitStack() as stack:
            for path in reversed(prepared.parents):
                stack.enter_context(windows_directory(path, internal=True))
            source = stack.enter_context(
                open_file(
                    Directory(prepared.parent, None), prepared.name, os.O_RDONLY, internal=True
                )
            )
            if os.fstat(source).st_size != size:
                refuse()
            release_root = registry_root / release
            for path in (registry_root, release_root):
                handle = stack.enter_context(windows_directory(path, internal=True))
                private_windows_acl(handle, ADMINISTRATORS)
            _, create_file, security, kernel = stack.enter_context(
                _private_creation(ADMINISTRATORS)
            )
            output = release_root / f"assigned-root-{layout_digest}.ext4"
            credentials = load_staged_guest_channel_keys(
                registry_root, release, authority_check=authority_check
            )
            keys = {
                "boot.key": credentials.boot,
                "command.key": credentials.command,
                "observation.key": credentials.observation,
            }
            authority_check()
            with (
                _open_new_private_file(
                    output, ADMINISTRATORS, create_file, security, kernel
                ) as sealed,
                os.fdopen(source, "rb", closefd=False) as public,
            ):
                remaining = size
                while remaining:
                    block = public.read(min(4 * 1024 * 1024, remaining))
                    if not block or sealed.write(block) != len(block):
                        refuse()
                    remaining -= len(block)
                if public.read(1):
                    refuse()
                sealed.flush()
                digest = seal_key_slots(
                    sealed,
                    offsets=offsets,
                    image_length=size,
                    image_sha256=image_digest,
                    keys=keys,
                    authority_check=authority_check,
                )
            authority_check()
            return SealedGuestPartition(output, digest, size)
    except (OSError, ValueError, RecursionError):
        refuse()

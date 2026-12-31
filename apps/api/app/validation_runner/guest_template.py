"""Fill only measured ext4 data blocks in a private copy of an inert template."""

import json
import os
import re
import sys
from contextlib import ExitStack
from hashlib import file_digest, sha256

from app.tool_execution.filesystem import Directory, open_file, read_bytes, windows_directory
from app.validation_runner.cleanup import private_acl, private_windows_acl
from app.validation_runner.guest_channel import _object
from app.validation_runner.guest_image_slots import (
    BLOCK_SIZE,
    CREDENTIAL_NAMES,
    slot_marker,
    validate_slots,
)
from app.validation_runner.guest_partition import SealedGuestPartition, refuse
from app.validation_runner.guest_unit_generator import DROP_IN, SIZES, checked_units
from app.validation_runner.source_storage import (
    ADMINISTRATORS,
    _open_new_private_file,
    _private_creation,
)
from app.validation_runner.windows_credential_store import load_staged_guest_channel_keys

CHUNK = 4 * 1024 * 1024


def read_layout(raw, expected, image):
    if not 0 < len(raw) <= 8192 or sha256(raw).hexdigest() != expected:
        refuse()
    value = json.loads(raw.decode("ascii"), object_pairs_hook=_object)
    if (
        type(value) is not dict
        or set(value) != {"schema", "imageSha256", "imageByteCount", "credentials", "configuration"}
        or value["schema"] != "jarvis-supervised-template-v1"
        or value["imageSha256"] != image
        or not re.fullmatch("[0-9a-f]{64}", image)
    ):
        refuse()
    size = value["imageByteCount"]
    validate_slots(value["credentials"], size)
    # A sector-aligned partition may end in a partial ext4 block. No
    # assignment slot may use that tail. validate_slots checked sector size.
    if not BLOCK_SIZE <= size <= 8589934592:
        refuse()
    slots = value["configuration"]
    if type(slots) is not dict or slots.keys() != SIZES.keys():
        refuse()
    used = set(value["credentials"].values())
    for name, length in SIZES.items():
        blocks = slots[name]
        if type(blocks) is not list or len(blocks) * BLOCK_SIZE != length:
            refuse()
        for offset in blocks:
            if (
                type(offset) is not int
                or not BLOCK_SIZE <= offset <= size - BLOCK_SIZE
                or offset % BLOCK_SIZE
                or offset in used
            ):
                refuse()
            used.add(offset)
    return value


def assignment_blocks(layout, bundle):
    if type(bundle) is not bytes or not 0 < len(bundle) <= 131072:
        refuse()
    value = json.loads(bundle.decode("ascii"), object_pairs_hook=_object)
    if type(value) is not dict or set(value) != {"assignment", "profile", "units"}:
        refuse()
    _, drop_in = checked_units(value["units"])
    result = {}

    def encode(field):
        if type(value[field]) is not dict or not value[field]:
            refuse()
        return json.dumps(value[field], sort_keys=True, separators=(",", ":")).encode("ascii")

    files = {
        "assignment.json": encode("assignment"),
        "profile.json": encode("profile"),
        "accounting.json": encode("units"),
        DROP_IN: drop_in.encode("ascii"),
    }
    for name, data in files.items():
        if len(data) > SIZES[name]:
            refuse()
        padded = data.ljust(SIZES[name])
        for i, offset in enumerate(layout["configuration"][name]):
            result[offset] = padded[i * BLOCK_SIZE : (i + 1) * BLOCK_SIZE]
    return result


def copy_partition(source, target, layout, bundle, keys, guard, *, replay=False):
    """Recheck the entire inert image before any key is written. Replays are read-only."""
    if (
        type(keys) is not dict
        or set(keys) != set(CREDENTIAL_NAMES)
        or any(type(k) is not bytes or len(k) != 32 or not any(k) for k in keys.values())
        or len(set(keys.values())) != len(CREDENTIAL_NAMES)
        or set(keys.values()) & {slot_marker(name) for name in CREDENTIAL_NAMES}
    ):
        refuse()
    blocks = assignment_blocks(layout, bundle)
    offsets = layout["credentials"]
    guard()
    if file_digest(source, "sha256").hexdigest() != layout["imageSha256"]:
        refuse()
    source.seek(0)
    guard()
    original, assigned = sha256(), sha256()
    size = layout["imageByteCount"]
    for position in range(0, size, CHUNK):
        length = min(size - position, CHUNK)
        data = bytearray(source.read(length))
        if len(data) != length:
            refuse()
        original.update(data)
        for offset, content in blocks.items():
            if position <= offset < position + length:
                start = offset - position
                if data[start : start + BLOCK_SIZE] != b" " * BLOCK_SIZE:
                    refuse()
                data[start : start + BLOCK_SIZE] = content
        for name, offset in offsets.items():
            if position <= offset < position + length:
                start = offset - position
                if data[start : start + 32] != slot_marker(name):
                    refuse()
                data[start : start + 32] = keys[name]
        assigned.update(data)
        if not replay and target.write(data) != length:
            refuse()
    if source.read(1) or original.hexdigest() != layout["imageSha256"]:
        refuse()
    if not replay:
        target.flush()
        os.fsync(target.fileno())
    target.seek(0)
    if file_digest(target, "sha256").digest() != assigned.digest():
        refuse()
    guard()
    return assigned.hexdigest()


def seal_template(root, scope, bundle, collector, guard):
    if (
        os.name != "nt"
        or not sys.flags.isolated
        or not root.is_absolute()
        or root.drive.startswith("\\\\")
        or ".." in root.parts
        or not re.fullmatch("release-[0-9a-f]{40}", scope.release)
    ):
        refuse()
    release = root / scope.release
    pin = sha256(bytes.fromhex(scope.template_layout_sha256) + sha256(bundle).digest()).hexdigest()
    destination = release / f"assigned-root-{pin}.ext4"
    guard()
    with ExitStack() as stack:
        for path in (root, release):
            private_windows_acl(
                stack.enter_context(windows_directory(path, internal=True)), ADMINISTRATORS
            )

        def file(name):
            fd = stack.enter_context(
                open_file(Directory(release, None), name, os.O_RDONLY, internal=True)
            )
            private_acl(fd, ADMINISTRATORS)
            return fd

        layout = read_layout(
            read_bytes(file("template-layout.json"), 8192),
            scope.template_layout_sha256,
            scope.template_sha256,
        )
        source = stack.enter_context(os.fdopen(file("template.ext4"), "rb", closefd=False))
        if os.fstat(source.fileno()).st_size != layout["imageByteCount"]:
            refuse()
        credentials = load_staged_guest_channel_keys(root, scope.release, authority_check=guard)
        keys = {
            "boot.key": credentials.boot,
            "command.key": credentials.command,
            "observation.key": credentials.observation,
        }
        if collector() in keys.values():
            refuse()
        replay = destination.exists()
        if replay:
            target = stack.enter_context(os.fdopen(file(destination.name), "rb", closefd=False))
        else:
            _, create, security, kernel = stack.enter_context(_private_creation(ADMINISTRATORS))
            target = stack.enter_context(
                _open_new_private_file(destination, ADMINISTRATORS, create, security, kernel)
            )
        digest = copy_partition(source, target, layout, bundle, keys, guard, replay=replay)
        return pin, SealedGuestPartition(destination, digest, layout["imageByteCount"])

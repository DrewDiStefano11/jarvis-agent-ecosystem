"""Validate fixed offline ext4 credential slots before writing protected keys."""

import os
import re
from hashlib import file_digest, sha256

CREDENTIAL_NAMES = ("boot.key", "command.key", "observation.key")
BLOCK_SIZE = 4096
KEY_SIZE = 32


def slot_marker(name):
    if name not in CREDENTIAL_NAMES:
        raise ValueError("Unknown guest credential slot.")
    return sha256(b"jarvis-offline-credential-slot-v1\0" + name.encode("ascii")).digest()


def validate_slots(offsets, image_length):
    if (
        type(offsets) is not dict
        or offsets.keys() != set(CREDENTIAL_NAMES)
        or type(image_length) is not int
        or image_length % 512
        or any(
            type(offset) is not int
            or offset < BLOCK_SIZE
            or offset % BLOCK_SIZE
            or offset > image_length - BLOCK_SIZE
            for offset in offsets.values()
        )
        or len(set(offsets.values())) != len(CREDENTIAL_NAMES)
    ):
        raise ValueError("Invalid guest credential slot layout.")


def seal_key_slots(image, *, offsets, image_length, image_sha256, keys, authority_check):
    """Seal an exclusive, protected image copy and return its new SHA-256.

    The host owns the file handle and independently pins the layout and input
    image. On interruption do not assign the incomplete copy to a guest.
    """
    validate_slots(offsets, image_length)
    if (
        not isinstance(image_sha256, str)
        or not re.fullmatch(r"[a-f0-9]{64}", image_sha256)
        or type(keys) is not dict
        or keys.keys() != set(CREDENTIAL_NAMES)
        or any(
            type(key) is not bytes or len(key) != KEY_SIZE or not any(key) for key in keys.values()
        )
        or len(set(keys.values())) != len(CREDENTIAL_NAMES)
        or set(keys.values()) & {slot_marker(name) for name in CREDENTIAL_NAMES}
    ):
        raise ValueError("Invalid guest credential seal inputs.")
    authority_check()
    if image.seek(0, 2) != image_length:
        raise ValueError("Prepared guest image length changed.")
    image.seek(0)
    if file_digest(image, "sha256").hexdigest() != image_sha256:
        raise ValueError("Prepared guest image digest changed.")
    for name, offset in offsets.items():
        image.seek(offset)
        if image.read(KEY_SIZE) != slot_marker(name):
            raise ValueError("Prepared guest credential marker changed.")
    authority_check()
    for name, offset in offsets.items():
        image.seek(offset)
        if image.write(keys[name]) != KEY_SIZE:
            raise OSError("Short guest credential slot write.")
    image.flush()
    os.fsync(image.fileno())
    for name, offset in offsets.items():
        image.seek(offset)
        if image.read(KEY_SIZE) != keys[name]:
            raise OSError("Guest credential slot readback failed.")
    image.seek(0)
    final_digest = file_digest(image, "sha256").hexdigest()
    authority_check()
    return final_digest

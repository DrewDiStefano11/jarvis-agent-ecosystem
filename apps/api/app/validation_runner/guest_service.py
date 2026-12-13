"""One protected guest command per service invocation. No enrollment or activation API."""

import json
import os
import sys
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from uuid import UUID

from pydantic import Field

from app.models.development_validation import Contract, Digest
from app.models.guest_observation import GuestCommandBinding
from app.models.validation_execution import Identifier
from app.tool_execution.filesystem import open_directory, open_file, read_bytes
from app.validation_runner.guest_boot_proof import prove_boot
from app.validation_runner.guest_channel import _object, publish_guest_observation
from app.validation_runner.guest_command import (
    execute_source_media_command,
    receive_guest_command,
    refuse,
)

_CREDENTIALS = Path("/run/credentials/jarvis-validation.service")


class _Assignment(Contract):
    binding: GuestCommandBinding
    command_key_id: Identifier
    observation_key_id: Identifier
    provisioning_digest: Digest | None = None
    image_digest: Digest | None = None
    image_byte_count: int | None = Field(default=None, strict=True, ge=1, le=140000000)


@dataclass(frozen=True, slots=True)
class _Enrollment:
    assignment: _Assignment
    command: bytes = field(repr=False)
    observation: bytes = field(repr=False)
    proof: bytes = field(repr=False)


def _decode(metadata, command, observation, boot, proof):
    try:
        payload = json.loads(metadata.decode("ascii"), object_pairs_hook=_object)
        if isinstance(payload, dict) and "preboot_binding" in payload:
            if payload.get("image_digest") is None or payload.get("image_byte_count") is None:
                refuse()
            original = payload.pop("preboot_binding")
            if not isinstance(original, dict) or "boot_id" in original or "binding" in payload:
                refuse()
            payload["binding"] = dict(original, boot_id=boot)
        assignment = _Assignment.model_validate(payload)
        if (
            (assignment.image_digest is None) != (assignment.image_byte_count is None)
            or assignment.binding.boot_id != UUID(boot)
            or not assignment.binding.boot_id.int
            or not assignment.binding.vm_id.int
            or assignment.command_key_id == assignment.observation_key_id
            or command == observation
            or proof == observation
            or proof == command
            or any(
                type(k) is not bytes or len(k) != 32 or not any(k)
                for k in (command, observation, proof)
            )
        ):
            refuse()
        return _Enrollment(assignment, command, observation, proof)
    except (UnicodeError, ValueError, TypeError, RecursionError):
        refuse()


def _load():
    if sys.platform != "linux" or os.geteuid() != 0:
        refuse()
    try:
        with ExitStack() as stack:
            parent = None
            for path in (*reversed(_CREDENTIALS.parents), _CREDENTIALS):
                parent = open_directory(
                    stack, path, parent=parent, leaf=path.name if parent else None, internal=True
                )
                stat = os.fstat(parent.fd)
                if stat.st_uid or stat.st_mode & 0o022:
                    refuse()
            if not os.fstatvfs(parent.fd).f_flag & os.ST_RDONLY:
                refuse()

            def credential(name, maximum):
                with open_file(parent, name, os.O_RDONLY, internal=True) as fd:
                    info = os.fstat(fd)
                    if info.st_uid or info.st_mode & 0o7777 != 0o400:
                        refuse()
                    return read_bytes(fd, maximum)

            return _decode(
                credential("assignment.json", 16384),
                credential("command.key", 32),
                credential("observation.key", 32),
                Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip(),
                credential("boot.key", 32),
            )
    except (OSError, UnicodeError):
        refuse()


def serve_once(medium, *, executor, authority_check, binding_check):
    """Trusted bootstrap supplies the executor, original journal checks and optical media."""
    authority_check()
    enrolled = _load()
    return _serve(enrolled, medium, executor, authority_check, binding_check)


def serve_optical_once(*, device_number, executor, authority_check, binding_check):
    """Cold-boot entry for one registered source DVD. No filesystem mount."""

    authority_check()
    enrolled = _load()
    return _serve_optical(
        enrolled,
        device_number=device_number,
        executor=executor,
        authority_check=authority_check,
        binding_check=binding_check,
    )


def _serve_optical(enrolled, *, device_number, executor, authority_check, binding_check):
    from app.validation_runner.media import pinned_optical_bytes

    assignment = enrolled.assignment
    if assignment.image_digest is None or assignment.image_byte_count is None:
        refuse()

    def guard():
        authority_check()
        binding_check(assignment.binding)

    with pinned_optical_bytes(
        "/dev/sr0",
        image_digest=assignment.image_digest,
        image_byte_count=assignment.image_byte_count,
        device_number=device_number,
        authority_check=guard,
    ) as (medium, read_guard):
        read_guard()
    guard()
    return _serve(enrolled, medium, executor, authority_check, binding_check)


def _serve(enrolled, medium, executor, authority_check, binding_check):
    assignment = enrolled.assignment
    if assignment.image_digest is not None:
        from hashlib import sha256

        if (
            type(medium) is not bytes
            or len(medium) != assignment.image_byte_count
            or sha256(medium).hexdigest() != assignment.image_digest
        ):
            refuse()
    expected = assignment.binding

    def guard():
        authority_check()
        binding_check(expected)

    def verify(binding):
        if binding != expected:
            refuse()
        guard()

    guard()
    command = receive_guest_command(
        authority_check=guard, ready=lambda: prove_boot(enrolled.proof, expected, guard)
    )
    verify(command.binding)
    signed = execute_source_media_command(
        command,
        medium,
        executor=executor,
        enrollment_id=expected.enrollment_id,
        vm_id=expected.vm_id,
        boot_id=expected.boot_id,
        host_keys={(expected.enrollment_id, assignment.command_key_id): enrolled.command},
        authority_check=guard,
        binding_check=verify,
        result_key_id=assignment.observation_key_id,
        result_key_provider=lambda: enrolled.observation,
    )
    verify(signed.binding)
    if signed.key_id != assignment.observation_key_id:
        refuse()
    publish_guest_observation(signed, authority_check=guard)
    guard()

"""One-shot original host command delivery; no service registration or activation.

The guest uses protected local plan/capsule/enrollment and durable execution claims.
No wire-selected argv, paths, plan, key or permission is accepted.
"""

import hmac
import os
import socket
import sys
from datetime import UTC, datetime, timedelta
from uuid import UUID

from app.core.errors import DomainError
from app.development_validation.evidence import verify_plan
from app.models.guest_observation import GuestCommandBinding, SignedGuestCommand
from app.validation_runner.catalog import describe_invocations
from app.validation_runner.guest_channel import _deadline, _receive, _remaining, _send
from app.validation_runner.guest_evidence import _tag
from app.validation_runner.isolation import verify_capsule

DOMAIN = b"jarvis-host-command-v1\0"
PORT = 19031
SERVICE_ID = "00004a57-facb-11e6-bd58-64006a7986d3"


def refuse():
    raise DomainError(
        "GUEST_COMMAND_UNAVAILABLE", "Protected command requires reconciliation.", 409
    )


def verify_binding(binding, plan, capsule):
    expected = GuestCommandBinding.model_validate(
        binding.model_dump(mode="json") if isinstance(binding, GuestCommandBinding) else binding
    )
    plan = verify_plan(plan)
    verify_capsule(
        capsule,
        plan,
        owner=expected.owner,
        journal_digest=capsule.journal_digest,
        native_inventory_digest=capsule.inventory_digest,
    )
    selected = next(
        (item for item in describe_invocations(plan) if item.gate == expected.gate), None
    )
    if (
        selected is None
        or selected.gate == "repository_integrity"
        or expected.execution_plan_hash != plan.execution_plan_hash
        or expected.capsule_digest != capsule.capsule_digest
        or expected.invocation_digest != selected.invocation_digest
    ):
        refuse()
    return expected


def seal_command(
    binding, *, key_id, key_provider, authority_check, now=None, execution_deadline=None
):
    authority_check()
    now = now or datetime.now(UTC)
    command = SignedGuestCommand(
        key_id=key_id,
        binding=binding,
        issued_at=now,
        expires_at=min(now + timedelta(seconds=15), execution_deadline)
        if execution_deadline is not None
        else now + timedelta(seconds=15),
        execution_deadline=execution_deadline,
        authentication_tag="0" * 64,
    )
    try:
        tag = _tag(
            DOMAIN, command.model_dump(mode="json", exclude={"authentication_tag"}), key_provider()
        )
    except Exception:
        refuse()
    authority_check()
    return command.model_copy(update={"authentication_tag": tag})


def _authenticate_signed_command(raw, *, host_keys, authority_check, now=None):
    authority_check()
    try:
        command = SignedGuestCommand.model_validate(
            raw.model_dump(mode="json") if isinstance(raw, SignedGuestCommand) else raw
        )
        key = host_keys.get((command.binding.enrollment_id, command.key_id))
        tag = _tag(DOMAIN, command.model_dump(mode="json", exclude={"authentication_tag"}), key)
        now = now or datetime.now(UTC)
        if (
            not hmac.compare_digest(tag, command.authentication_tag)
            or not command.issued_at <= now < command.expires_at
        ):
            refuse()
    except (TypeError, ValueError, AttributeError):
        refuse()
    authority_check()
    return command


def authenticate_command(
    raw, *, binding, plan, capsule, host_keys, authority_check, binding_check, now=None
):
    authority_check()
    expected = verify_binding(binding, plan, capsule)
    command = _authenticate_signed_command(
        raw, host_keys=host_keys, authority_check=authority_check, now=now
    )
    if command.binding != expected:
        refuse()
    binding_check(expected)
    authority_check()
    return command


def receive_guest_execution_context(
    raw, medium, *, enrollment_id, vm_id, boot_id, host_keys, authority_check, binding_check
):
    """Resolve only the context selected by an authenticated original command.

    Enrollment/VM/boot arguments come from protected native service configuration,
    never the medium or candidate. This function grants no execution authority.
    """
    from app.validation_runner.media import source_payload_from_media
    from app.validation_runner.source_transfer import capsule_from_payload

    command = _authenticate_signed_command(
        raw, host_keys=host_keys, authority_check=authority_check
    )
    expected = command.binding
    if command.execution_deadline is None or (
        expected.enrollment_id,
        str(expected.vm_id),
        str(expected.boot_id),
    ) != (enrollment_id, str(vm_id), str(boot_id)):
        refuse()

    def guard():
        authority_check()
        binding_check(expected)
        if datetime.now(UTC) >= command.execution_deadline:
            refuse()

    guard()  # Identity and signature precede parsing any untrusted media metadata.
    payload = source_payload_from_media(medium, authority_check=guard)
    capsule = capsule_from_payload(payload, expected.capsule_digest, authority_check=guard)
    if capsule.execution_plan is None:
        refuse()
    authenticate_command(
        command,
        binding=expected,
        plan=capsule.execution_plan,
        capsule=capsule,
        host_keys=host_keys,
        authority_check=guard,
        binding_check=binding_check,
    )
    guard()
    return command, capsule, payload


def execute_command(
    raw,
    *,
    executor,
    binding,
    plan,
    capsule,
    host_keys,
    authority_check,
    binding_check,
    result_key_id,
    result_key_provider,
):
    """Protected service bridge. The executor's native durable claim is mandatory."""
    command = authenticate_command(
        raw,
        binding=binding,
        plan=plan,
        capsule=capsule,
        host_keys=host_keys,
        authority_check=authority_check,
        binding_check=binding_check,
    )
    from app.validation_runner.guest_systemd import ProtectedGuestExecutor

    if type(executor) is not ProtectedGuestExecutor:
        refuse()
    if command.execution_deadline is None:
        refuse()
    expected = command.binding

    def guard(checked):
        authority_check()
        if checked != expected:
            refuse()
        binding_check(checked)

    return executor.execute_authenticated(
        plan,
        capsule,
        expected.owner,
        expected.command_run_id,
        expected.gate,
        binding=expected.model_dump(mode="json"),
        key_id=result_key_id,
        key_provider=result_key_provider,
        binding_check=guard,
        execution_deadline=command.execution_deadline,
    )


def execute_source_media_command(
    raw,
    medium,
    *,
    executor,
    enrollment_id,
    vm_id,
    boot_id,
    host_keys,
    authority_check,
    binding_check,
    result_key_id,
    result_key_provider,
):
    """Protected service composition: signed context -> source -> existing executor."""
    from app.validation_runner.guest_systemd import ProtectedGuestExecutor
    from app.validation_runner.source_transfer import ensure_linux_guest_source

    if type(executor) is not ProtectedGuestExecutor:
        refuse()
    command, capsule, payload = receive_guest_execution_context(
        raw,
        medium,
        enrollment_id=enrollment_id,
        vm_id=vm_id,
        boot_id=boot_id,
        host_keys=host_keys,
        authority_check=authority_check,
        binding_check=binding_check,
    )
    expected = command.binding

    def guard(checked=expected):
        authority_check()
        if checked != expected or datetime.now(UTC) >= command.execution_deadline:
            refuse()
        binding_check(checked)

    guard()
    # Fixed root from protected executor configuration, never from media/message.
    ensure_linux_guest_source(executor.source, capsule, payload, authority_check=guard)
    guard()
    return executor.execute_authenticated(
        capsule.execution_plan,
        capsule,
        expected.owner,
        expected.command_run_id,
        expected.gate,
        binding=expected.model_dump(mode="json"),
        key_id=result_key_id,
        key_provider=result_key_provider,
        binding_check=guard,
        execution_deadline=command.execution_deadline,
    )


class NativeGuestCommandChannel:
    def __init__(self, *, authority_check, boundary_check):
        self.guard, self.boundary = authority_check, boundary_check
        if not callable(self.guard) or not callable(self.boundary):
            refuse()

    def send(self, command, *, authority_check):
        if os.name != "nt" or not all(hasattr(socket, n) for n in ("AF_HYPERV", "HV_PROTOCOL_RAW")):
            refuse()
        try:
            command = SignedGuestCommand.model_validate(command.model_dump(mode="json"))
            blocked = {
                UUID(v)
                for v in (
                    "00000000-0000-0000-0000-000000000000",
                    "ffffffff-ffff-ffff-ffff-ffffffffffff",
                    "90db8b89-0d35-4f79-8ce9-49ea0ac8b7cd",
                    "e0e16197-dd56-4a10-9195-5ee7a155a838",
                    "a42e7cda-d03f-480c-9cc2-a4de20abb878",
                )
            }
            if command.binding.vm_id in blocked:
                refuse()

            def guard():
                self.guard()
                self.boundary(command.binding)
                if not command.issued_at <= datetime.now(UTC) < command.expires_at:
                    refuse()

            # Perform the full journal, VM and permission check immediately
            # before connecting. The guest waits five seconds for the entire
            # frame including EOF. Within it, challenge the independent live
            # cutoff and verify binding and expiry on every write.
            authority_check()
            guard()
            deadline = _deadline(5)
            with socket.socket(
                socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW
            ) as connection:
                connection.settimeout(
                    min(
                        _remaining(deadline, guard),
                        max(0, (command.expires_at - datetime.now(UTC)).total_seconds()),
                    )
                )
                target = (str(command.binding.vm_id), SERVICE_ID)
                connection.connect(target)
                if tuple(connection.getpeername()) != target:
                    refuse()
                _send(connection, command.model_dump(mode="json"), deadline, guard)
        except (OSError, ValueError, TypeError):
            refuse()


def receive_guest_command(*, authority_check, ready=None):
    """Root service receives one host frame; authentication precedes execution."""
    if sys.platform != "linux" or os.geteuid() != 0 or not hasattr(socket, "AF_VSOCK"):
        refuse()
    try:
        deadline = _deadline(5)
        _remaining(deadline, authority_check)
        with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM, 0) as listener:
            listener.bind((socket.VMADDR_CID_ANY, PORT))
            listener.listen(1)
            if ready is not None:
                ready()
                # The protected host must authenticate the boot, recheck the
                # VM and record its one-shot claim before it can connect.
                # Waiting for that connection grants no execution authority.
                deadline = _deadline(30)
            while True:
                listener.settimeout(min(0.1, _remaining(deadline, authority_check)))
                try:
                    connection, peer = listener.accept()
                    break
                except TimeoutError:
                    continue
            with connection:
                if peer[0] != socket.VMADDR_CID_HOST:
                    refuse()
                return SignedGuestCommand.model_validate(
                    _receive(connection, min(deadline, _deadline(5)), authority_check)
                )
    except (OSError, ValueError, TypeError):
        refuse()

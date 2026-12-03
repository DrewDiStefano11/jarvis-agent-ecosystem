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


def authenticate_command(
    raw, *, binding, plan, capsule, host_keys, authority_check, binding_check, now=None
):
    authority_check()
    try:
        expected = verify_binding(binding, plan, capsule)
        command = SignedGuestCommand.model_validate(
            raw.model_dump(mode="json") if isinstance(raw, SignedGuestCommand) else raw
        )
        key = host_keys.get((expected.enrollment_id, command.key_id))
        tag = _tag(DOMAIN, command.model_dump(mode="json", exclude={"authentication_tag"}), key)
        now = now or datetime.now(UTC)
        if (
            command.binding != expected
            or not hmac.compare_digest(tag, command.authentication_tag)
            or not command.issued_at <= now < command.expires_at
        ):
            refuse()
    except (TypeError, ValueError, AttributeError):
        refuse()
    binding_check(expected)
    authority_check()
    return command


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
                authority_check()
                if not command.issued_at <= datetime.now(UTC) < command.expires_at:
                    refuse()

            deadline = _deadline(5)
            with socket.socket(
                socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW
            ) as connection:
                connection.settimeout(_remaining(deadline, guard))
                target = (str(command.binding.vm_id), SERVICE_ID)
                connection.connect(target)
                if tuple(connection.getpeername()) != target:
                    refuse()
                _send(connection, command.model_dump(mode="json"), deadline, guard)
        except (OSError, ValueError, TypeError):
            refuse()


def receive_guest_command(*, authority_check):
    """Root service receives one host frame; authentication precedes execution."""
    if sys.platform != "linux" or os.geteuid() != 0 or not hasattr(socket, "AF_VSOCK"):
        refuse()
    try:
        deadline = _deadline(5)
        _remaining(deadline, authority_check)
        with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM, 0) as listener:
            listener.bind((socket.VMADDR_CID_ANY, PORT))
            listener.listen(1)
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
                    _receive(connection, deadline, authority_check)
                )
    except (OSError, ValueError, TypeError):
        refuse()

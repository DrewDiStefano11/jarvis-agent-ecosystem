"""Fresh proof of the independently provisioned assignment, never execution authority."""

import hmac
import os
import secrets
import socket
import sys
from datetime import UTC, datetime
from time import monotonic, sleep
from uuid import UUID

from app.development_validation.planner import digest
from app.models.development_validation import Contract, Digest
from app.models.guest_observation import GuestCommandBinding
from app.validation_runner.guest_channel import (
    _deadline,
    _receive,
    _remaining,
    _send,
    refuse,
)

PORT = 19033
SERVICE_ID = "00004a59-facb-11e6-bd58-64006a7986d3"


class _Challenge(Contract):
    nonce: Digest
    authentication: Digest


class _Proof(Contract):
    binding: GuestCommandBinding
    authentication: Digest


def _tag(secret, role, nonce, payload):
    if type(secret) is not bytes or len(secret) != 32 or not any(secret):
        refuse()
    message = b"jarvis-boot-v1/" + role + bytes.fromhex(nonce) + bytes.fromhex(digest(payload))
    return hmac.digest(secret, message, "sha256").hex()


def _challenge(secret, vm_id):
    nonce = secrets.token_hex(32)
    return _Challenge(nonce=nonce, authentication=_tag(secret, b"host", nonce, str(vm_id)))


def _answer(raw, secret, binding):
    challenge = _Challenge.model_validate(raw)
    expected = _tag(secret, b"host", challenge.nonce, str(binding.vm_id))
    if not hmac.compare_digest(expected, challenge.authentication) or not binding.boot_id.int:
        refuse()
    return _Proof(
        binding=binding,
        authentication=_tag(secret, b"guest", challenge.nonce, binding.model_dump(mode="json")),
    )


def _verify(raw, secret, challenge, claim):
    proof = _Proof.model_validate(raw)
    binding = proof.binding
    expected = _tag(secret, b"guest", challenge.nonce, binding.model_dump(mode="json"))
    if (
        not hmac.compare_digest(expected, proof.authentication)
        or not binding.boot_id.int
        or binding.vm_id != claim.vm_id
        or binding.enrollment_id != claim.enrollment_id
        or binding.journal_id != claim.journal_id
        or binding.started_digest != claim.started_digest
        or binding.capsule_digest != claim.capsule_digest
        or binding.execution_plan_hash != claim.plan_hash
        or binding.command_run_id != claim.command_run_id
    ):
        refuse()
    return binding


def prove_boot(secret, binding, guard):
    """Called by root only after loading the protected local assignment and kernel ID."""
    if sys.platform != "linux" or os.geteuid() != 0 or not hasattr(socket, "AF_VSOCK"):
        refuse()
    end = _deadline(30)
    _remaining(end, guard)
    with socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM, 0) as listener:
        listener.bind((socket.VMADDR_CID_ANY, PORT))
        listener.listen(1)
        while True:
            listener.settimeout(min(0.1, _remaining(end, guard)))
            try:
                conn, peer = listener.accept()
                break
            except TimeoutError:
                continue
        with conn:
            if peer[0] != socket.VMADDR_CID_HOST:
                refuse()
            limit = min(end, _deadline(5))
            answer = _answer(_receive(conn, limit, guard), secret, binding)
            _send(conn, answer.model_dump(mode="json"), limit, guard)


def authenticate_boot(secret, claim, guard):
    """Retry only while connecting to the cold guest. Never repeat a challenge."""
    if (
        os.name != "nt"
        or not hasattr(socket, "AF_HYPERV")
        or not hasattr(socket, "HV_PROTOCOL_RAW")
        or not claim.vm_id.int
        or claim.vm_id
        in {
            UUID(x)
            for x in (
                "ffffffff-ffff-ffff-ffff-ffffffffffff",
                "90db8b89-0d35-4f79-8ce9-49ea0ac8b7cd",
                "e0e16197-dd56-4a10-9195-5ee7a155a838",
                "a42e7cda-d03f-480c-9cc2-a4de20abb878",
            )
        }
    ):
        refuse()
    target = (str(claim.vm_id), SERVICE_ID)
    challenge = _challenge(secret, claim.vm_id)
    end = monotonic() + min(90, (claim.deadline - datetime.now(UTC)).total_seconds())
    while True:
        _remaining(end, guard)
        with socket.socket(socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW) as conn:
            # Include repeated, independent watchdog challenges when receiving
            # the proof. The guest's frame bound and claim deadline are unchanged.
            limit = min(end, _deadline(15))
            conn.settimeout(min(5, _remaining(limit, guard)))
            try:
                conn.connect(target)
            except (ConnectionRefusedError, TimeoutError):
                # No challenge has been sent. All subsequent errors, including
                # a partial frame or a receive timeout, terminate this boot.
                pass
            else:
                if tuple(conn.getpeername()) != target:
                    refuse()
                _send(conn, challenge.model_dump(mode="json"), limit, guard)
                verified = _verify(_receive(conn, limit, guard), secret, challenge, claim)
                _remaining(limit, guard)
                return verified
        sleep(min(0.25, _remaining(end, guard)))

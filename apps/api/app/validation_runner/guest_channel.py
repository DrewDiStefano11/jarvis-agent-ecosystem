"""Fixed Hyper-V/VSOCK signed-result transport. No commands or TCP fallback.

Not registered by the app. Protected service/key enrollment and real containment
acceptance are operator prerequisites; framing or a socket is not authority.
"""

import json
import os
import socket
import sys
from datetime import UTC, datetime
from time import monotonic, sleep
from uuid import UUID

from app.core.errors import DomainError
from app.models.guest_observation import GuestCommandBinding, SignedGuestObservation

MAGIC = b"JVOB\x01"
MAXIMUM_BYTES = 65536
PORT = 19030
SERVICE_ID = "00004a56-facb-11e6-bd58-64006a7986d3"


def refuse():
    raise DomainError(
        "GUEST_CHANNEL_UNAVAILABLE", "Protected result channel requires reconciliation.", 409
    ) from None


def _deadline(seconds):
    if type(seconds) not in (int, float) or not 0 < seconds <= 30:
        refuse()
    return monotonic() + seconds


def _remaining(deadline, guard):
    guard()
    remaining = deadline - monotonic()
    if remaining <= 0:
        refuse()
    return remaining


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def _constant(value):
    raise ValueError("nonfinite JSON")


def encode_frame(payload):
    try:
        if type(payload) is not dict:
            refuse()
        raw = json.dumps(payload, separators=(",", ":"), allow_nan=False).encode("utf-8")
        if not 0 < len(raw) <= MAXIMUM_BYTES:
            refuse()
        return MAGIC + len(raw).to_bytes(4, "big") + raw
    except (TypeError, ValueError, RecursionError):
        refuse()


def _receive(connection, deadline, guard):
    def read(size, *, eof=False):
        result = bytearray()
        while len(result) < size:
            connection.settimeout(min(0.1, _remaining(deadline, guard)))
            try:
                part = connection.recv(min(4096, size - len(result)))
            except TimeoutError:
                continue
            if not part:
                if eof and not result:
                    return b""
                refuse()
            result.extend(part)
        return bytes(result)

    try:
        header = read(len(MAGIC) + 4)
        size = int.from_bytes(header[len(MAGIC) :], "big")
        if header[: len(MAGIC)] != MAGIC or not 0 < size <= MAXIMUM_BYTES:
            refuse()
        payload = read(size)
        # One frame per connection; EOF is mandatory, no ignored suffix or retry.
        if read(1, eof=True):
            refuse()
        value = json.loads(
            payload.decode("utf-8"), object_pairs_hook=_object, parse_constant=_constant
        )
        if type(value) is not dict:
            refuse()
        _remaining(deadline, guard)
        return value
    except (OSError, ValueError, TypeError, RecursionError):
        refuse()


def receive_frame(connection, *, authority_check, timeout_seconds=5):
    return _receive(connection, _deadline(timeout_seconds), authority_check)


def _send(connection, payload, deadline, guard):
    raw = encode_frame(payload)
    offset = 0
    while offset < len(raw):
        connection.settimeout(min(0.1, _remaining(deadline, guard)))
        sent = connection.send(raw[offset:])
        if sent <= 0:
            refuse()
        offset += sent
    _remaining(deadline, guard)
    connection.shutdown(socket.SHUT_WR)


class NativeGuestObservationChannel:
    """Host read only; exact VM from protected binding, fixed result service."""

    def __init__(self, *, authority_check, boundary_check, execution_deadline=None):
        self.execution_deadline = execution_deadline
        self.guard, self.boundary = authority_check, boundary_check
        if not callable(self.guard) or not callable(self.boundary):
            refuse()

    def receive(self, binding):
        if os.name != "nt" or not all(
            hasattr(socket, name) for name in ("AF_HYPERV", "HV_PROTOCOL_RAW")
        ):
            refuse()
        try:
            binding = GuestCommandBinding.model_validate(
                binding.model_dump(mode="json")
                if isinstance(binding, GuestCommandBinding)
                else binding
            )
            # No Hyper-V wildcard, broadcast, parent or loopback target.
            blocked = {
                UUID(value)
                for value in (
                    "00000000-0000-0000-0000-000000000000",
                    "ffffffff-ffff-ffff-ffff-ffffffffffff",
                    "90db8b89-0d35-4f79-8ce9-49ea0ac8b7cd",
                    "e0e16197-dd56-4a10-9195-5ee7a155a838",
                    "a42e7cda-d03f-480c-9cc2-a4de20abb878",
                )
            }
            if binding.vm_id in blocked:
                refuse()

            def guard():
                self.guard()
                self.boundary(binding)

            target = (str(binding.vm_id), SERVICE_ID)
            return self._receive_once(target, binding, guard)
        except (OSError, ValueError, TypeError):
            refuse()

    def _receive_once(self, target, binding, guard):
        # Guest only listens once work finishes. Retry a refused connection
        # before any exchange, never a frame, partial read or uncertain connect.
        end = self.execution_deadline
        if end is not None:
            if not isinstance(end, datetime) or end.tzinfo is None:
                refuse()
            seconds = (end - datetime.now(UTC)).total_seconds()
            if not 0 < seconds <= 3600:
                refuse()
            limit = monotonic() + seconds
        else:
            limit = _deadline(5)

        def current():
            guard()
            if end is not None and datetime.now(UTC) >= end:
                refuse()

        while True:
            _remaining(limit, current)
            with socket.socket(
                socket.AF_HYPERV, socket.SOCK_STREAM, socket.HV_PROTOCOL_RAW
            ) as connection:
                # A full native VM inspection and watchdog challenge surrounds
                # each frame read. Charge these against the hard execution
                # deadline, with a separate bound on the connect operation.
                deadline = min(limit, _deadline(30 if end is not None else 5))
                connection.settimeout(min(5, _remaining(deadline, current)))
                try:
                    connection.connect(target)
                except ConnectionRefusedError:
                    if end is None:
                        refuse()
                else:
                    if tuple(connection.getpeername()) != target:
                        refuse()
                    value = _receive(connection, deadline, current)
                    observed = SignedGuestObservation.model_validate(value)
                    if observed.binding != binding:
                        refuse()
                    _remaining(deadline, current)
                    return observed
            sleep(min(0.25, _remaining(limit, current)))


def publish_guest_observation(observation, *, authority_check):
    """Protected Linux service publishes an already sealed native observation.

    Does not start execution, sign candidate output, accept commands or enroll keys.
    One host connection, one frame; interrupted sends require reconciliation.
    """
    if sys.platform != "linux" or os.geteuid() != 0 or not hasattr(socket, "AF_VSOCK"):
        refuse()
    try:
        observation = SignedGuestObservation.model_validate(
            observation.model_dump(mode="json")
            if isinstance(observation, SignedGuestObservation)
            else observation
        )
        # A completed result may precede the host's post-dispatch checks.
        # No command is accepted here. Retain the five-second frame bound.
        deadline = _deadline(30)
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
                _send(
                    connection,
                    observation.model_dump(mode="json"),
                    min(deadline, _deadline(5)),
                    authority_check,
                )
    except (OSError, ValueError, TypeError):
        refuse()

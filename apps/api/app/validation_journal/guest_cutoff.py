"""One-shot maintenance watchdog over a private inherited Windows message pipe.

The deployment supplies a separate maintenance process with its own database
sessions and verified assignment. No listeners, serialized objects or requests
for a VM, permission, operation or deadline are accepted over this pipe.
"""

import os
import secrets
from time import monotonic, time

from app.core.errors import DomainError
from app.development_validation.planner import digest
from app.validation_journal.guest_boot import GuestBootClaim, GuestBootFence, refuse


def _binding(claim):
    if type(claim) is not GuestBootClaim:
        refuse()
    return bytes.fromhex(digest(claim.model_dump(mode="json")))


def _limit(claim):
    remaining = claim.deadline.timestamp() - time()
    if not 0 < remaining <= 300:
        refuse()
    return monotonic() + remaining


def _check(end, claim):
    if monotonic() >= end or time() >= claim.deadline.timestamp():
        refuse()


def _private(pipe):
    if os.name != "nt":
        refuse()
    from multiprocessing.connection import PipeConnection

    if type(pipe) is not PipeConnection or not pipe.readable or not pipe.writable or pipe.closed:
        refuse()


class CutoffClient:
    """Controller end. Only the protected launcher may supply this handle."""

    def __init__(self, pipe, monitor_pid, claim):
        _private(pipe)
        if type(monitor_pid) is not int or monitor_pid <= 0 or monitor_pid == os.getpid():
            refuse()
        self.monitor = None
        self.pipe = pipe
        self.peer = monitor_pid.to_bytes(8, "big")
        self.identity = _binding(claim)
        self.end = _limit(claim)

    def check(self, claim):
        if _binding(claim) != self.identity:
            refuse()
        _check(self.end, claim)
        challenge = self.identity + secrets.token_bytes(16)
        self.pipe.send_bytes(challenge)
        if not self.pipe.poll(min(3, max(0, self.end - monotonic()))):
            refuse()
        if self.pipe.recv_bytes(56) != self.peer + challenge:
            refuse()
        _check(self.end, claim)


def watch_boot(pipe, fence, intent, capsule, claim, *, ready=None):
    """Maintenance process. The first successful check arms irreversible cleanup."""
    _private(pipe)
    if type(fence) is not GuestBootFence:
        refuse()
    with pipe:
        identity = _binding(claim)
        end = _limit(claim)
        fence.require_current(intent, capsule, claim)
        try:
            if ready is not None:
                ready.set()
            while True:
                _check(end, claim)
                try:
                    readable = pipe.poll(min(0.5, max(0, end - monotonic())))
                except (EOFError, BrokenPipeError):
                    return
                if readable:
                    try:
                        challenge = pipe.recv_bytes(48)
                    except (EOFError, BrokenPipeError):
                        return
                    if len(challenge) != 48 or challenge[:32] != identity:
                        refuse()
                    fence.require_current(intent, capsule, claim)
                    _check(end, claim)
                    try:
                        pipe.send_bytes(os.getpid().to_bytes(8, "big") + challenge)
                    except BrokenPipeError:
                        return
                else:
                    try:
                        fence.require_current(intent, capsule, claim)
                    except DomainError:
                        # A committed measurement consumes the started gate.
                        # No further heartbeat or execution permit is issued.
                        fence.measured(intent, claim)
                        return
        finally:
            fence.stop_owned(intent.registration.binding)

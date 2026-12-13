"""Single-gate protected composition. No route, worker registration or authority grants."""

import multiprocessing
import os
import sys
from contextlib import contextmanager
from datetime import UTC, datetime
from types import FunctionType

from app.validation_journal.guest_boot import GuestBootClaim, GuestBootFence, refuse
from app.validation_journal.guest_cutoff import CutoffClient, watch_boot
from app.validation_runner.media import NativeMediaDelivery


def _monitor(pipe, ready, encoded, reopen):
    # Only a trusted deployment function and a non-secret claim cross spawn.
    # The child reopens the native DB and protected credentials independently.
    try:
        with pipe:
            claim = GuestBootClaim.model_validate_json(encoded)
            with reopen(claim) as (fence, intent, capsule):
                watch_boot(pipe, fence, intent, capsule, claim, ready=ready)
    except BaseException:
        # Never expose deployment paths, authorization context or credentials.
        raise SystemExit(1) from None


@contextmanager
def _watchdog(claim, reopen):
    if (
        os.name != "nt"
        or type(claim) is not GuestBootClaim
        or type(reopen) is not FunctionType
        or reopen.__closure__
        or reopen.__qualname__ != reopen.__name__
        or reopen.__module__ == "__main__"
    ):
        refuse()
    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe(duplex=True)
    with parent, child:
        ready = ctx.Event()
        process = ctx.Process(
            target=_monitor, args=(child, ready, claim.model_dump_json(), reopen), daemon=False
        )
        process.start()
        try:
            child.close()
            client = CutoffClient(parent, process.pid, claim)
            client.monitor = process
            seconds = min(20, (claim.deadline - datetime.now(UTC)).total_seconds())
            if seconds <= 0 or not ready.wait(seconds) or not process.is_alive():
                refuse()
            client.check(claim)
            yield client
        finally:
            parent.close()
            # Never kill the independent maintenance process to meet a timeout.
            if process.is_alive():
                process.join(20)
            if process.exitcode is None:
                refuse()
            code = process.exitcode
            process.close()
            if code:
                refuse()


def run_protected_gate(
    fence,
    delivery,
    intent,
    capsule,
    *,
    registry_root,
    enrollment_digest,
    start_script_digest,
    reopen_maintenance,
    boot_key_provider,
    command_key_id,
    command_key_provider,
    observation_key_id,
    boundary_check,
    collector,
):
    """Inside enrolled_source_session, after independent deployment and stop approval."""
    if (
        os.name != "nt"
        or not sys.flags.isolated
        or type(fence) is not GuestBootFence
        or type(delivery) is not NativeMediaDelivery
        or delivery.effects is not fence.delivery
    ):
        refuse()
    fence.guard()
    claim = fence.claim(intent, capsule)
    with _watchdog(claim, reopen_maintenance) as cutoff:
        with fence.running_gate(
            delivery,
            intent,
            capsule,
            registry_root=registry_root,
            enrollment_digest=enrollment_digest,
            start_script_digest=start_script_digest,
            claim=claim,
            cutoff=cutoff,
        ) as active:
            if active != claim:
                refuse()
            snapshot = fence.delivery.exchange_started_gate(
                intent,
                capsule,
                boot_fence=fence,
                boot_claim=claim,
                cutoff=cutoff,
                boot_key_provider=boot_key_provider,
                command_key_id=command_key_id,
                command_key_provider=command_key_provider,
                observation_key_id=observation_key_id,
                boundary_check=boundary_check,
                authority_check=fence.guard,
                collector=collector,
            )
    # A monitor exit or a pipe message can never serve as execution evidence.
    current = fence.measured(intent, claim)
    if current != snapshot:
        refuse()
    return current

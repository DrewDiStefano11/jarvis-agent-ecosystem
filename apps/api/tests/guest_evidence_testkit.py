"""Deterministic root-observation fixtures; never executes candidate code."""

from app.development_validation.planner import digest


def binding(
    plan, owner, capsule, selected, *, journal_id="journal-fixture", started_digest="a" * 64
):
    return dict(
        enrollment_id="fixture-enrollment",
        vm_id="12345678-1234-1234-1234-123456789abc",
        boot_id="aaaaaaaa-1234-1234-1234-123456789abc",
        owner=owner.model_dump(mode="json"),
        journal_id=journal_id,
        started_digest=started_digest,
        capsule_digest=capsule.capsule_digest,
        execution_plan_hash=plan.execution_plan_hash,
        command_run_id="command-fixture",
        gate=selected.gate,
        invocation_digest=selected.invocation_digest,
    )


def observations(owner, command_run_id, selected):
    return tuple(
        dict(
            unit="jarvis-validation-"
            + digest(
                [owner.model_dump(mode="json"), command_run_id, selected.invocation_digest, index]
            )[:32]
            + ".service",
            invocation_id=f"{index + 1:032x}",
            pid=100 + index,
            exit_code=0,
            native_result="success",
            cpu_time_ms=5,
            peak_memory_bytes=4096,
            populated=0,
            oom_kill=0,
            process_limit_events=0,
            stdout_digest="a" * 64,
            stderr_digest="b" * 64,
            output_bytes=2,
        )
        for index in range(len(selected.invocations))
    )


def frame_pair():
    import os
    import secrets
    import socket

    if os.name != "nt":
        return socket.socketpair()
    # The Windows socketpair fallback can block in accept after a failed
    # nonblocking connect. Use real loopback streams with exclusive binds.
    for attempt in range(16):
        with socket.socket() as listener:
            listener.settimeout(3)
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            # Port zero can repeat the same pair in TIME_WAIT. Only after
            # that collision, sample dynamic ports and skip unavailable ones.
            port = 0 if not attempt else 49152 + secrets.randbelow(16384)
            try:
                listener.bind(("127.0.0.1", port))
            except OSError as exc:
                if port and exc.winerror in (10013, 10048) and attempt < 15:
                    continue
                raise
            listener.listen(1)
            client = socket.socket()
            try:
                client.settimeout(3)
                client.connect(listener.getsockname())
                peer, address = listener.accept()
                if address != client.getsockname():
                    peer.close()
                    raise AssertionError("Unexpected loopback peer")
                peer.settimeout(3)
                return peer, client
            except BaseException as exc:
                client.close()
                if not isinstance(exc, OSError) or exc.winerror != 10048 or attempt == 15:
                    raise

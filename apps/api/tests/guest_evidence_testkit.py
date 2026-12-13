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

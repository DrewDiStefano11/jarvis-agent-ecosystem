"""Single-gate authenticated result consumption; never starts or repeats execution."""

from datetime import UTC, datetime

from app.models.guest_observation import GuestCommandBinding
from app.validation_journal.service import fail


def prepare(service, actor, workspace_id, request, journal_id, *, binding):
    expected = GuestCommandBinding.model_validate(
        binding.model_dump(mode="json") if isinstance(binding, GuestCommandBinding) else binding
    )
    snapshot = service.read(actor, workspace_id, journal_id)
    if (
        snapshot.intent.owner != expected.owner
        or snapshot.intent.journal_id != expected.journal_id
        or snapshot.intent.plan.execution_plan_hash != expected.execution_plan_hash
        or not snapshot.steps
        or snapshot.steps[-1].gate != expected.gate
        or snapshot.steps[-1].command_run_id != expected.command_run_id
        or snapshot.steps[-1].state not in {"started", "measured"}
    ):
        fail("GUEST_OBSERVATION_INVALID", "Evidence does not match the original started command.")
    if snapshot.steps[-1].state == "measured":
        with service.repository.sessions() as session:
            history = service._entries(session, expected.owner.task_id, journal_id)
        started = history[-2]
        if (
            started.kind != "step_started"
            or started.entry_digest != expected.started_digest
            or started.command_run_id != expected.command_run_id
        ):
            fail("GUEST_OBSERVATION_INVALID", "Evidence does not match recorded command intent.")
        service.verifier.verify(snapshot.steps[-1].receipt)
    # Includes current policy/source/approval/lease/attempt/stop and native
    # checkpoint fences. No guest assertion supplies or renews this authority.
    snapshot = service.acknowledge(actor, workspace_id, request, snapshot)
    if snapshot.steps[-1].state == "started" and snapshot.digest != expected.started_digest:
        fail("GUEST_OBSERVATION_INVALID", "Evidence does not match acknowledged started intent.")
    return expected, snapshot


def consume(
    service, actor, workspace_id, request, journal_id, *, collector, binding, capsule, observation
):
    expected, snapshot = prepare(service, actor, workspace_id, request, journal_id, binding=binding)
    step = snapshot.steps[-1]
    if step.state == "measured":
        original = step.receipt
        measurement = collector.measure(
            observation,
            binding=expected,
            plan=snapshot.intent.plan,
            capsule=capsule,
            started_at=original.measurement.started_at,
            finished_at=original.measurement.finished_at,
        )
        service.verifier.verify(original)
        if measurement != original.measurement:
            fail("GUEST_OBSERVATION_INVALID", "Recovery cannot replace recorded measurements.")
        return service.acknowledge(actor, workspace_id, request, snapshot)
    if snapshot.digest != expected.started_digest:
        fail("GUEST_OBSERVATION_INVALID", "Evidence does not match acknowledged started intent.")
    receipt = collector.capture(
        observation,
        binding=expected,
        plan=snapshot.intent.plan,
        capsule=capsule,
        started_at=snapshot.updated_at,
        finished_at=datetime.now(UTC),
    )
    return service.advance(
        actor,
        workspace_id,
        request,
        journal_id,
        expected_sequence=snapshot.sequence,
        kind="step_result",
        gate=expected.gate,
        command_run_id=expected.command_run_id,
        receipt=receipt,
    )

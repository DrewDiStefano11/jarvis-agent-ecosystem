"""Durable one-shot dispatch; an uncertain command is never automatically resent."""

import hmac
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.event import listen

from app.db.models import AuditEventRow, DevelopmentWorkspaceRow, SystemStateRow
from app.models.agent_runtime import AgentRunSnapshot, AgentRunSpecification
from app.models.guest_observation import SignedGuestCommand
from app.operating_source_validation import SOURCE_DECISION, OperatingSourceValidation
from app.repositories.task_leases import _utc
from app.validation_journal.guest_evidence import prepare
from app.validation_journal.reducer import fold
from app.validation_journal.service import fail
from app.validation_runner.guest_command import (
    DOMAIN,
    NativeGuestCommandChannel,
    seal_command,
    verify_binding,
)
from app.validation_runner.guest_evidence import _tag


def recorded_signature_matches(command, signing_key):
    """Check durable command identity without treating its lifetime as authority."""
    return hmac.compare_digest(
        _tag(DOMAIN, command.model_dump(mode="json", exclude={"authentication_tag"}), signing_key),
        command.authentication_tag,
    )


def gate_deadline(snapshot, gate):
    # For a live started step the last journal timestamp is the durable start,
    # also used for guest evidence. Staging and lease renewal cannot move it.
    selected = next(c for c in snapshot.intent.plan.commands if c.gate == gate)
    return snapshot.updated_at + timedelta(seconds=selected.timeout_seconds)


def _native_deadline(service, actor, request, expected, snapshot, session):
    # Read original native records; a message/quantity/model never grants time.
    lease = service.repository.leases._require_lease(
        session, expected.owner.task_id, request.worker_id, request.lease_token, datetime.now(UTC)
    )
    approval = session.get(AuditEventRow, request.approval_id)
    try:
        approval_end = datetime.fromisoformat(approval.payload["payload"]["expiresAt"])
        if approval_end.tzinfo is None or approval_end.utcoffset() is None:
            raise ValueError("missing native approval time")
        ends = [
            _utc(lease.expires_at),
            approval_end,
            gate_deadline(snapshot, expected.gate),
        ]
        if approval.event_type == SOURCE_DECISION:
            row = session.get(DevelopmentWorkspaceRow, expected.owner.workspace_id)
            source = OperatingSourceValidation(service)
            _, grant = source.require_live(
                session, actor, request, approval, row, expected_plan=snapshot.intent.plan
            )
            ends.append(source.require_progress(session, actor, row, request, grant, approval_end))
        run = service.repository.runtime(session, expected.owner.runtime_run_id)
        specification = AgentRunSpecification.model_validate_json(run.specification_json)
        runtime_snapshot = AgentRunSnapshot.model_validate_json(run.snapshot_json)
        persisted_deadline = _utc(run.deadline) if run.deadline is not None else None
        if (
            specification != runtime_snapshot.specification
            or persisted_deadline != specification.deadline
        ):
            raise ValueError("incoherent native run deadline")
        if specification.deadline is not None:
            ends.append(specification.deadline)
        deadline = min(ends)
        if deadline <= datetime.now(UTC):
            raise ValueError("native authority expired")
        return deadline
    except (AttributeError, KeyError, TypeError, ValueError, StopIteration):
        fail("GUEST_COMMAND_UNAVAILABLE", "Native execution deadline unavailable.")


def dispatch(
    service,
    actor,
    workspace_id,
    request,
    journal_id,
    *,
    channel,
    binding,
    capsule,
    key_id,
    key_provider,
    boundary_check,
    current_boot=None,
):
    if type(channel) is not NativeGuestCommandChannel:
        fail("GUEST_COMMAND_UNAVAILABLE", "Protected native command channel required.")
    expected, snapshot = prepare(service, actor, workspace_id, request, journal_id, binding=binding)
    if snapshot.steps[-1].state != "started":
        fail("GUEST_COMMAND_UNAVAILABLE", "Only the original started gate may be dispatched.")
    verify_binding(expected, snapshot.intent.plan, capsule)
    with service.repository.sessions() as session:
        origin = service._entries(session, expected.owner.task_id, journal_id)[0]
    if capsule.journal_digest != origin.entry_digest:
        fail("GUEST_COMMAND_UNAVAILABLE", "Capsule does not bind the original journal intent.")
    with service.repository.sessions() as session:
        execution_deadline = _native_deadline(service, actor, request, expected, snapshot, session)

    if current_boot is not None:
        execution_deadline = min(execution_deadline, current_boot())

    def guard():
        if current_boot is not None and current_boot() < execution_deadline:
            fail("GUEST_BOOT_UNAVAILABLE", "Boot authority shortened.")
        current, checked = prepare(
            service, actor, workspace_id, request, journal_id, binding=expected
        )
        if (
            current != expected
            or checked.digest != snapshot.digest
            or checked.steps[-1].state != "started"
        ):
            fail("GUEST_COMMAND_UNAVAILABLE", "Original command authority changed.")
        boundary_check(expected)
        with service.repository.sessions() as session:
            if (
                _native_deadline(service, actor, request, expected, checked, session)
                < execution_deadline
            ):
                fail("GUEST_COMMAND_UNAVAILABLE", "Native execution authority was shortened.")

    guard()
    try:
        signing_key = key_provider()
    except Exception:
        fail("GUEST_COMMAND_UNAVAILABLE", "Protected command signing key unavailable.")
    # Recheck after key access, including the independent boot cutoff. The
    # cutoff peer also needs the native writer and must not be called inside it.
    guard()

    def claim():
        with service.repository.leases._write() as session:
            # Existing global state serializes stop, lease fences and competing claims.
            if (
                session.scalar(
                    select(SystemStateRow).where(SystemStateRow.id == 1).with_for_update()
                )
                is None
            ):
                fail("GUEST_COMMAND_UNAVAILABLE", "Native runtime state unavailable.")
            row, _, plan = service._fence(actor, workspace_id, request, session)
            checked = fold(service._entries(session, row.task_id, journal_id))
            if checked != snapshot or plan != snapshot.intent.plan:
                fail("GUEST_COMMAND_UNAVAILABLE", "Original command journal changed.")
            if (
                _native_deadline(service, actor, request, expected, checked, session)
                < execution_deadline
            ):
                fail("GUEST_COMMAND_UNAVAILABLE", "Native execution authority was shortened.")
            history = list(
                session.scalars(
                    select(AuditEventRow)
                    .where(
                        AuditEventRow.task_id == row.task_id,
                        AuditEventRow.event_type == "development_validation.guest_command_dispatch",
                    )
                    .limit(129)
                )
            )
            if len(history) >= 129:
                fail(
                    "GUEST_COMMAND_UNAVAILABLE", "Command dispatch history requires reconciliation."
                )
            for event in history:
                try:
                    previous = SignedGuestCommand.model_validate(
                        event.payload["payload"]["command"]
                    )
                    # Expired commands remain durable claims. Verify their signature
                    # before reading identifiers; malformed lineage cannot hide one.
                    # A task's key rotation requires explicit reconciliation, not a
                    # permissive verification fallback or automatic claim reset.
                    if previous.key_id != key_id or not recorded_signature_matches(
                        previous, signing_key
                    ):
                        fail(
                            "GUEST_COMMAND_UNAVAILABLE",
                            "Command dispatch history is unauthenticated.",
                        )
                except (KeyError, TypeError, ValueError):
                    fail("GUEST_COMMAND_UNAVAILABLE", "Command dispatch history is invalid.")
                if previous.binding.journal_id == expected.journal_id and (
                    previous.binding.started_digest == expected.started_digest
                    or previous.binding.command_run_id == expected.command_run_id
                ):
                    fail(
                        "GUEST_COMMAND_ALREADY_CLAIMED",
                        "Recover evidence or reconcile; never resend.",
                    )

            # Start the short transmission window only after acquiring the
            # serialized writer, fencing the source and rejecting prior claims.
            # No credential retrieval or peer round trip inside this lock.
            def signing_authority():
                if (
                    datetime.now(UTC) >= execution_deadline
                    or _native_deadline(service, actor, request, expected, checked, session)
                    < execution_deadline
                ):
                    fail("GUEST_COMMAND_UNAVAILABLE", "Original command authority changed.")

            command = seal_command(
                expected,
                key_id=key_id,
                key_provider=lambda: signing_key,
                authority_check=signing_authority,
                execution_deadline=execution_deadline,
            )
            boundary_check(expected)

            def require_time(transaction):
                transaction.flush()
                if datetime.now(UTC) >= min(command.expires_at, execution_deadline):
                    fail("GUEST_COMMAND_UNAVAILABLE", "Native command claim expired.")

            # The independent boundary check can span the command or boot deadline.
            require_time(session)
            listen(session, "before_commit", require_time, once=True)
            service._emit(
                session,
                actor,
                row.task_id,
                "guest_command_dispatch",
                {
                    "command": command.model_dump(mode="json"),
                    "state": "claimed",
                },
            )

        return command

    command = service.with_queued_source(actor, workspace_id, request, claim)
    service.repository.leases.repository.refresh_event_cursor()
    # The exact native channel invokes guard before opening its socket.
    # Keep native reauthorization on both sides of the bounded frame.
    channel.send(command, authority_check=guard)
    guard()
    # Delivery is not execution evidence. Only the signed observation consumer
    # may advance the existing started journal step to measured.
    return command

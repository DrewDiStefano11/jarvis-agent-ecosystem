"""Durable one-shot dispatch; an uncertain command is never automatically resent."""

import hmac

from sqlalchemy import select

from app.db.models import AuditEventRow, SystemStateRow
from app.models.guest_observation import SignedGuestCommand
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

    def guard():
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

    guard()
    try:
        signing_key = key_provider()
    except Exception:
        fail("GUEST_COMMAND_UNAVAILABLE", "Protected command signing key unavailable.")
    command = seal_command(
        expected,
        key_id=key_id,
        key_provider=lambda: signing_key,
        authority_check=guard,
    )
    with service.repository.leases._write() as session:
        # Existing global state serializes stop, lease fences and competing claims.
        if (
            session.scalar(select(SystemStateRow).where(SystemStateRow.id == 1).with_for_update())
            is None
        ):
            fail("GUEST_COMMAND_UNAVAILABLE", "Native runtime state unavailable.")
        row, _, plan = service._fence(actor, workspace_id, request, session)
        checked = fold(service._entries(session, row.task_id, journal_id))
        if checked != snapshot or plan != snapshot.intent.plan:
            fail("GUEST_COMMAND_UNAVAILABLE", "Original command journal changed.")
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
            fail("GUEST_COMMAND_UNAVAILABLE", "Command dispatch history requires reconciliation.")
        for event in history:
            try:
                previous = SignedGuestCommand.model_validate(event.payload["payload"]["command"])
                # Expired commands remain durable claims. Verify their signature
                # before reading identifiers; malformed lineage cannot hide one.
                # A task's key rotation requires explicit reconciliation, not a
                # permissive verification fallback or automatic claim reset.
                if previous.key_id != key_id or not hmac.compare_digest(
                    _tag(
                        DOMAIN,
                        previous.model_dump(mode="json", exclude={"authentication_tag"}),
                        signing_key,
                    ),
                    previous.authentication_tag,
                ):
                    fail(
                        "GUEST_COMMAND_UNAVAILABLE", "Command dispatch history is unauthenticated."
                    )
            except (KeyError, TypeError, ValueError):
                fail("GUEST_COMMAND_UNAVAILABLE", "Command dispatch history is invalid.")
            if previous.binding.journal_id == expected.journal_id and (
                previous.binding.started_digest == expected.started_digest
                or previous.binding.command_run_id == expected.command_run_id
            ):
                fail(
                    "GUEST_COMMAND_ALREADY_CLAIMED", "Recover evidence or reconcile; never resend."
                )
        boundary_check(expected)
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
    service.repository.leases.repository.refresh_event_cursor()
    guard()
    channel.send(command, authority_check=guard)
    guard()
    # Delivery is not execution evidence. Only the signed observation consumer
    # may advance the existing started journal step to measured.
    return command

"""Read-only reconciliation evidence for one originally dispatched guest command."""

from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, DevelopmentWorkspaceRow
from app.development_validation.planner import digest
from app.models.guest_observation import GuestCommandRecoveryStatus, SignedGuestCommand
from app.validation_journal.guest_command import recorded_signature_matches
from app.validation_journal.reducer import fold
from app.validation_journal.service import fail


def _invalid():
    fail(
        "GUEST_RECOVERY_EVIDENCE_INVALID",
        "Protected command recovery evidence is incomplete or invalid.",
    )


def _authenticated_claims(service, actor, task_id, command_keys, session):
    service.workspace.authorize(actor, task_id, session)
    events = session.scalars(
        select(AuditEventRow)
        .where(
            AuditEventRow.task_id == task_id,
            AuditEventRow.event_type == "development_validation.guest_command_dispatch",
        )
        .limit(129)
    ).all()
    if len(events) > 128:
        _invalid()
    claims = []
    for event in events:
        try:
            body = event.payload["payload"]
            command = SignedGuestCommand.model_validate(body["command"])
            binding = command.binding
            key = command_keys.get((binding.enrollment_id, command.key_id))
            authenticated = (
                body["state"] == "claimed"
                and binding.owner.task_id == task_id
                and recorded_signature_matches(command, key)
            )
        except (DomainError, AttributeError, KeyError, TypeError, ValueError):
            authenticated = False
        if not authenticated:
            _invalid()
        claims.append((event.id, command))
    return claims


def _result_evidence(service, actor, entries, started, result, binding_digest, issued_at):
    try:
        service.verifier.verify(result.receipt)
    except (DomainError, AttributeError, TypeError, ValueError):
        _invalid()
    measurement = result.receipt.measurement
    if (
        result.previous_digest != started.entry_digest
        or measurement.guest_binding_digest != binding_digest
        or measurement.native_observation_digest is None
        or measurement.finished_at < issued_at
    ):
        _invalid()
    checkpoint = service._checkpoint(actor, fold(entries[: result.sequence]))[0]
    if measurement.outcome not in {"passed", "failed"} or measurement.exit_code is None:
        state = "receipt_requires_reconciliation"
    elif checkpoint is None:
        state = "terminal_receipt_pending_checkpoint"
    else:
        state = "terminal_receipt_acknowledged"
    return dict(
        state=state,
        receipt_digest=digest(result.receipt.model_dump(mode="json")),
        receipt_checkpoint_id=checkpoint.checkpoint_id if checkpoint is not None else None,
    )


def read_recovery_status(
    service, actor, workspace_id, journal_id, command_run_id, *, command_keys
) -> GuestCommandRecoveryStatus:
    snapshot = service.read(actor, workspace_id, journal_id)
    owner = snapshot.intent.owner
    runtime = service.runtime.read_run_authorized(owner.runtime_run_id, actor)
    if runtime.specification.task_id != owner.task_id:
        _invalid()
    step = next((item for item in snapshot.steps if item.command_run_id == command_run_id), None)
    if step is None:
        fail("GUEST_RECOVERY_COMMAND_NOT_FOUND", "Journal command was not found.", 404)
    with service.repository.sessions() as session:
        workspace = session.get(DevelopmentWorkspaceRow, workspace_id)
        if (
            workspace is None
            or workspace.task_id != owner.task_id
            or workspace.runtime_run_id != owner.runtime_run_id
        ):
            _invalid()
        claims = _authenticated_claims(service, actor, owner.task_id, command_keys, session)
        entries = service._entries(session, owner.task_id, journal_id)
    try:
        if fold(entries) != snapshot:
            _invalid()
    except ValueError:
        _invalid()
    started = next(
        (
            entry
            for entry in entries
            if entry.kind == "step_started" and entry.command_run_id == command_run_id
        ),
        None,
    )
    matched = [
        (event_id, command)
        for event_id, command in claims
        if command.binding.journal_id == journal_id
        and (
            command.binding.command_run_id == command_run_id
            or (started is not None and command.binding.started_digest == started.entry_digest)
        )
    ]
    evidence = dict(state="no_dispatch_claim")
    if matched:
        if len(matched) != 1 or started is None:
            _invalid()
        event_id, command = matched[0]
        binding = command.binding
        if (
            binding.owner != owner
            or binding.execution_plan_hash != snapshot.intent.plan.execution_plan_hash
            or binding.command_run_id != command_run_id
            or binding.gate != step.gate
            or binding.started_digest != started.entry_digest
            or command.issued_at < started.timestamp
            or service._checkpoint(actor, fold(entries[: started.sequence]))[0] is None
        ):
            _invalid()
        binding_digest = digest(binding.model_dump(mode="json"))
        evidence = dict(
            state="dispatch_claimed", claim_event_id=event_id, guest_binding_digest=binding_digest
        )
        result = next(
            (
                entry
                for entry in entries
                if entry.kind == "step_result" and entry.command_run_id == command_run_id
            ),
            None,
        )
        if result is not None:
            evidence.update(
                _result_evidence(
                    service, actor, entries, started, result, binding_digest, command.issued_at
                )
            )
    # Recheck live read authority after verifying retained evidence. A worker
    # lease or execution approval may expire without erasing original claims.
    if service.read(actor, workspace_id, journal_id) != snapshot:
        _invalid()
    service.runtime.read_run_authorized(owner.runtime_run_id, actor)
    return GuestCommandRecoveryStatus(
        workspace_id=workspace_id,
        task_id=owner.task_id,
        journal_id=journal_id,
        command_run_id=command_run_id,
        gate=step.gate,
        started_digest=started.entry_digest if started is not None else None,
        **evidence,
    )

"""Authenticated approval for an acknowledged native commit selection."""

from app.development_agent.context import refuse
from app.development_agent.native_validation import (
    QueuedCommitStateReader,
    capture,
    workspace_binding,
)
from app.development_validation.evidence import ReceiptVerifier
from app.operating_source_validation import OperatingSourceValidation
from app.validation_journal.service import ValidationJournalService


def queued_validation_journal(app, workspace_id, dispatch_id, approval):
    # Check the active selection inside the journal's write fence. The native
    # reader verifies the original lease, acknowledged queue and on-disk source.
    def read(row, session):
        actor, _, selection, request = workspace_binding(app, row, session)
        if (
            selection.dispatch_id != dispatch_id
            or selection.queue_id != approval.queue_id
            or selection.validation_execution_plan_hash != approval.expected_execution_plan_hash
        ):
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        return capture(app, actor, workspace_id, request)

    return ValidationJournalService(app, state_reader=read, receipt_verifier=ReceiptVerifier({}))


def approve_queued_source_validation(app, operator, workspace_id, dispatch_id, approval):
    journal = queued_validation_journal(app, workspace_id, dispatch_id, approval)
    return journal.approve(operator, workspace_id, approval.expected_execution_plan_hash)


def approve_policy_source_validation(app, actor, workspace_id, dispatch_id, approval):
    journal = ValidationJournalService(
        app, state_reader=QueuedCommitStateReader(app), receipt_verifier=ReceiptVerifier({})
    )
    return OperatingSourceValidation(journal).approve(
        actor, workspace_id, approval, dispatch_id=dispatch_id
    )

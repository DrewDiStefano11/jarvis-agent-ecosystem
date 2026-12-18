"""Authenticated approval for an acknowledged native commit selection."""

from app.development_agent.context import refuse
from app.development_agent.native_validation import capture, workspace_binding
from app.development_validation.evidence import ReceiptVerifier
from app.validation_journal.service import ValidationJournalService


def approve_queued_source_validation(app, operator, workspace_id, dispatch_id, approval):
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

    journal = ValidationJournalService(app, state_reader=read, receipt_verifier=ReceiptVerifier({}))
    return journal.approve(operator, workspace_id, approval.expected_execution_plan_hash)

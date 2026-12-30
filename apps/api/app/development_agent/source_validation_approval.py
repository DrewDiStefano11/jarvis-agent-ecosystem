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


def review_plan(state):
    """A measured local test change. No caller-selected paths or commands."""
    import re

    from app.development_validation.evidence import build_execution_plan

    if len(state.changes) != 1:
        refuse("DEVELOPMENT_LOCAL_REVIEW_SCOPE")
    change = state.changes[0]
    if (
        not re.fullmatch(r"apps/api/tests/test_[a-z0-9_]{1,96}[.]py", change.path)
        or change.before_mode not in {None, "100644"}
        or change.after_mode != "100644"
    ):
        refuse("DEVELOPMENT_LOCAL_REVIEW_SCOPE")
    plan = build_execution_plan(state, boundary="iteration", affected_backend_tests=(change.path,))
    if (
        plan.validation.blocked_paths
        or tuple(command.gate for command in plan.commands)
        != ("backend_ruff", "backend_tests", "repository_integrity")
        or plan.validation.gates[1].targets != (change.path,)
    ):
        refuse("DEVELOPMENT_LOCAL_REVIEW_SCOPE")
    return plan


def queued_validation_journal(app, workspace_id, dispatch_id, approval):
    # The native reader rechecks the acknowledged queue and Git state inside the write fence.
    from app.development_validation.evidence import build_execution_plan

    def read(row, session):
        actor, _, selection, request = workspace_binding(app, row, session)
        if (
            row.id != workspace_id
            or selection.dispatch_id != dispatch_id
            or selection.queue_id != approval.queue_id
            or (
                approval.purpose == "publication"
                and getattr(
                    approval,
                    "expected_execution_plan_hash",
                    selection.validation_execution_plan_hash,
                )
                != selection.validation_execution_plan_hash
            )
        ):
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        if approval.purpose == "committed_head":
            return QueuedCommitStateReader(app).read_for_queue(
                row, session, selection.queue_id, dispatch_id=dispatch_id, committed_head=True
            )[0]
        state = capture(app, actor, workspace_id, request)
        if (
            build_execution_plan(state, boundary="publication").execution_plan_hash
            != selection.validation_execution_plan_hash
        ):
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        return state

    return ValidationJournalService(
        app,
        state_reader=read,
        receipt_verifier=ReceiptVerifier({}),
        manual_purpose=approval.purpose,
    )


def preview_queued_source_validation(app, operator, workspace_id, dispatch_id, choice):
    journal = queued_validation_journal(app, workspace_id, dispatch_id, choice)
    with journal.repository.sessions() as session:
        journal._operator(operator, workspace_id, session)
        return journal._plan(operator, workspace_id, session)[2]


def approve_queued_source_validation(app, operator, workspace_id, dispatch_id, approval):
    journal = queued_validation_journal(app, workspace_id, dispatch_id, approval)
    return journal.approve(
        operator,
        workspace_id,
        approval.expected_execution_plan_hash,
        valid_for_seconds=approval.valid_for_seconds,
        manual_selection={
            "queueId": approval.queue_id,
            "dispatchId": dispatch_id,
            "purpose": approval.purpose,
        },
    )


def approve_policy_source_validation(app, actor, workspace_id, dispatch_id, approval):
    journal = ValidationJournalService(
        app, state_reader=QueuedCommitStateReader(app), receipt_verifier=ReceiptVerifier({})
    )
    return OperatingSourceValidation(journal).approve(
        actor, workspace_id, approval, dispatch_id=dispatch_id
    )

"""Exact operator decision for the source selected by the native queue."""

from app.models.development_validation import Contract, Digest


class ApproveQueuedSourceValidation(Contract):
    queue_id: Digest
    expected_execution_plan_hash: Digest

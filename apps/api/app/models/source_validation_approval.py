"""Exact operator decision for the source selected by the native queue."""

from typing import Literal

from pydantic import Field

from app.models.development_validation import Contract, Digest

ValidationPurpose = Literal["publication", "review", "committed_head"]


class QueuedSourceValidation(Contract):
    queue_id: Digest
    purpose: ValidationPurpose = "publication"


class ApproveQueuedSourceValidation(QueuedSourceValidation):
    expected_execution_plan_hash: Digest
    valid_for_seconds: int = Field(default=300, ge=1, le=3600, strict=True)

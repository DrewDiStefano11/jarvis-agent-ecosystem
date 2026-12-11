"""Independent review of frozen native PR delivery; never execution/merge authority."""

from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.models.agent_runtime import (
    RuntimeCommand,
    RuntimeContract,
    ensure_utc_datetime,
    validate_safe_text,
)
from app.models.publication_lifecycle import PublicationSnapshot
from app.models.self_build import Commit, Digest, Identifier


class ReviewNativePublicationCommand(RuntimeCommand):
    # Intentionally absent from generic runtime command/HTTP unions.
    command_type: Literal["review_native_publication"] = "review_native_publication"
    actor_reference: str = Field(min_length=1, max_length=120)
    workspace_id: Identifier
    publication_id: Identifier
    expected_queue_id: Digest
    expected_publication_digest: Digest
    expected_review_proof_digest: Digest
    expected_checkpoint_id: str = Field(min_length=1, max_length=120)
    expected_attempt_id: str = Field(min_length=1, max_length=120)
    expected_task_updated_at: datetime
    decision: Literal["accept", "reject"]
    reason: str = Field(min_length=3, max_length=2000)

    @field_validator("expected_task_updated_at")
    @classmethod
    def aware_position(cls, value):
        return ensure_utc_datetime(value, field_name="expected_task_updated_at")

    @field_validator("reason")
    @classmethod
    def safe_reason(cls, value):
        if not value.strip():
            raise ValueError("Review reason cannot be blank")
        return validate_safe_text(value, field_name="publication_review.reason")


class NativePublicationReviewReceipt(RuntimeContract):
    id: Identifier
    task_id: Identifier
    workspace_id: Identifier
    publication_id: Identifier
    queue_id: Digest
    publication_digest: Digest
    review_proof_digest: Digest
    checkpoint_id: str = Field(min_length=1, max_length=120)
    attempt_id: str = Field(min_length=1, max_length=120)
    run_id: str = Field(min_length=1, max_length=120)
    command_id: str = Field(min_length=1, max_length=120)
    command_hash: Digest
    actor_id: str = Field(min_length=1, max_length=120)
    decision: Literal["accept", "reject"]
    pr_number: int = Field(gt=0, strict=True)
    pr_url: str = Field(min_length=1, max_length=2048)
    commit_sha: Commit
    original_task_updated_at: datetime
    original_run_version: int = Field(ge=1)
    reviewed_at: datetime
    automatic_merge_allowed: Literal[False] = False
    current_validation_claimed: Literal[False] = False
    physical_capacity_released: Literal[False] = False


class NativePublicationReviewItem(RuntimeContract):
    task_id: Identifier
    task_title: str = Field(min_length=1, max_length=200)
    task_updated_at: datetime
    run_version: int = Field(ge=1)
    queue_id: Digest
    attempt_id: str = Field(min_length=1, max_length=120)
    review_proof_digest: Digest
    review_checkpoint_id: str = Field(min_length=1, max_length=120)
    publication: PublicationSnapshot
    receipt: NativePublicationReviewReceipt | None = None

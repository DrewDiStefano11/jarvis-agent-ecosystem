"""Operator decisions bind immutable model evidence to native runtime position."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import Field, field_validator, model_serializer, model_validator

from app.models.agent_runtime import AgentId, CommandId, RuntimeCommand, RuntimeContract, TaskId
from app.models.autonomous_worker import ModelExecutionResult


class ResultReviewerSetup(RuntimeContract):
    confirmation: Literal["enable_local_result_review"]


class ResultReviewer(RuntimeContract):
    actorId: str


class ReviewResultCommand(RuntimeCommand):
    command_type: Literal["review_result"] = "review_result"
    actor_reference: str = Field(min_length=1, max_length=120)
    execution_id: str = Field(min_length=1, max_length=80)
    expected_result_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_checkpoint_id: str = Field(min_length=1, max_length=120)
    expected_task_updated_at: datetime
    decision: Literal["accept", "request_changes", "reject"]
    reason: str = Field(min_length=3, max_length=2000)
    revised_request: str | None = Field(default=None, min_length=3, max_length=2000)
    development_request: str | None = Field(default=None, min_length=3, max_length=2000)

    @model_serializer(mode="wrap")
    def preserve_command_identity(self, handler):
        value = handler(self)
        if self.development_request is None:
            value.pop("development_request", None)
        return value

    @model_validator(mode="after")
    def validate_revision(self):
        if (self.decision == "request_changes") != (self.revised_request is not None):
            raise ValueError("Only request_changes requires a full revised_request")
        if self.development_request is not None and (
            self.decision != "accept" or len(self.development_request.strip()) < 3
        ):
            raise ValueError("Development requires acceptance and a full operator request")
        if self.expected_task_updated_at.tzinfo is None:
            raise ValueError("expected_task_updated_at requires a timezone")
        if not self.reason.strip() or (
            self.revised_request is not None and not self.revised_request.strip()
        ):
            raise ValueError("Review text cannot be blank")
        return self


class ResultReviewItem(RuntimeContract):
    execution: ModelExecutionResult
    taskTitle: str
    taskUpdatedAt: datetime
    runVersion: int
    checkpointId: str
    canDraftDevelopment: bool = False


class ResultReviewReceipt(RuntimeContract):
    id: str
    executionId: str
    taskId: str
    actorId: str
    commandId: str
    decision: Literal["accept", "request_changes", "reject"]
    resultHash: str
    artifactId: str | None = None
    correctionTaskId: str | None = None
    developmentTaskId: str | None = None
    reviewedAt: datetime

    @model_serializer(mode="wrap")
    def preserve_receipt_shape(self, handler):
        value = handler(self)
        if self.developmentTaskId is None:
            value.pop("developmentTaskId", None)
        return value


class ReviewedArtifact(RuntimeContract):
    id: str
    taskId: str
    name: str
    summary: str
    createdAt: datetime
    resultHash: str
    review: ResultReviewReceipt


FeedbackDigest = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
FeedbackReference = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")]


class ResultFeedbackTarget(RuntimeContract):
    taskId: TaskId
    executionId: FeedbackReference
    executionRequestHash: FeedbackDigest
    reviewId: FeedbackReference
    resultHash: FeedbackDigest
    reviewDigest: FeedbackDigest
    decision: Literal["accept", "request_changes", "reject"]


class RecordResultFeedback(RuntimeContract):
    commandId: CommandId
    review: ResultFeedbackTarget
    category: Literal[
        "user_preference",
        "task_correction",
        "workflow_improvement",
        "implementation_defect",
        "incorrect_assumption",
        "inadequate_research",
        "model_selection",
        "missing_skill",
        "task_decomposition",
        "operational_issue",
    ]
    scope: Literal["task", "workflow"]
    supersedes: FeedbackDigest | None = None


class ResultFeedbackReceipt(RecordResultFeedback):
    id: FeedbackDigest
    actorId: AgentId
    recordedAt: datetime

    @field_validator("recordedAt")
    @classmethod
    def timestamp_has_timezone(cls, value):
        if value.utcoffset() is None:
            raise ValueError("Feedback timestamp requires a timezone")
        return value


class ResultFeedbackHistory(RuntimeContract):
    review: ResultFeedbackTarget
    entries: tuple[ResultFeedbackReceipt, ...] = Field(max_length=32)

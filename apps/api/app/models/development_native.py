"""Explicit operator-selected native requests; selectors never grant effects."""

from typing import Literal

from pydantic import Field, model_validator

from app.models.development_review import ReadDevelopmentAdmission
from app.models.development_validation import Contract, Digest
from app.models.git_execution import ExecuteNativeCommit, NativeCommitPlan
from app.models.publication_lifecycle import AdvancePublication
from app.models.self_build import Identifier
from app.models.validation_execution import ExecutionPlan
from app.self_build.policy import digest


class PreviewDevelopmentNative(ReadDevelopmentAdmission):
    execution: ExecuteNativeCommit


class CommitValidationPreview(Contract):
    native_plan: NativeCommitPlan
    validation: ExecutionPlan
    journal_id: Identifier


class QueueDevelopmentCommit(PreviewDevelopmentNative):
    execution_actor_id: Identifier
    validation_journal_id: Identifier
    validation_execution_plan_hash: Digest
    supersedes_queue_id: Digest | None = None


class QueueDevelopmentPublication(ReadDevelopmentAdmission):
    execution_actor_id: Identifier
    publication: AdvancePublication
    supersedes_queue_id: Digest | None = None


class NativeQueueSelection(Contract):
    schema_version: Literal["1.0"] = "1.0"
    kind: Literal["commit", "publication"]
    queue_id: Digest
    supersedes_queue_id: Digest | None = None
    task_id: Identifier
    workspace_id: Identifier
    dispatch_id: Digest
    actor_id: Identifier
    queued_by: Identifier
    runtime_run_id: Identifier
    attempt_id: Identifier
    root_plan_hash: Digest
    editing_record_id: Digest
    editing_plan_hash: Digest
    refs: dict[str, str] = Field(max_length=8, repr=False)
    validation_journal_id: Identifier
    validation_execution_plan_hash: Digest

    @model_validator(mode="after")
    def exact(self):
        if "lease_token" in self.refs or any(
            len(k) > 100 or len(v) > 200 for k, v in self.refs.items()
        ):
            raise ValueError("native references exceed selection scope")
        if self.queue_id != digest(self.model_dump(mode="json", exclude={"queue_id"})):
            raise ValueError("native selection hash differs")
        return self

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.models.context import ReviewedArtifactReference
from app.models.conversation import ConversationId, MessageText
from app.models.result_review import FeedbackReference

ProjectId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
MemoryText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1600)]
MemoryTopic = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
SearchText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=160)]
MemoryCategory = Literal["preference", "fact", "instruction", "project_note"]
MemorySource = Literal["user_provided", "inferred", "model_generated"]
MemoryStatus = Literal["active", "suggested", "superseded", "deleted"]


class MemoryDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: MemoryText
    category: MemoryCategory
    projectId: ProjectId | None = None
    topic: MemoryTopic | None = None
    expiresAt: AwareDatetime | None = None
    conversationId: ConversationId | None = None
    turnId: UUID | None = None
    source: MemorySource = "user_provided"

    @model_validator(mode="after")
    def validate_source(self):
        if self.category == "project_note" and self.projectId is None:
            raise ValueError("Project notes require a project.")
        if self.turnId and not self.conversationId:
            raise ValueError("A source turn requires its conversation.")
        if self.source != "user_provided" and not self.turnId:
            raise ValueError("Suggestions require a source turn.")
        return self


class MemoryRecord(MemoryDraft):
    id: UUID
    status: MemoryStatus
    revision: int
    createdAt: datetime
    updatedAt: datetime
    supersedesId: UUID | None = None


class MemoryMutation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    revision: int = Field(ge=1, strict=True)


class MemoryCorrection(MemoryMutation):
    text: MemoryText
    expiresAt: AwareDatetime | None = None


class MemoryQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText | None = None
    projectId: ProjectId | None = None
    scope: Literal["all", "global", "project"] = "all"
    category: MemoryCategory | None = None
    source: MemorySource | None = None
    status: Literal["active", "suggested", "superseded"] = "active"
    updatedAfter: AwareDatetime | None = None
    updatedBefore: AwareDatetime | None = None
    limit: int = Field(default=20, ge=1, le=50)

    @model_validator(mode="after")
    def validate_filters(self):
        if self.scope == "project" and self.projectId is None:
            raise ValueError("Project scope requires a project.")
        if self.scope == "global" and self.projectId is not None:
            raise ValueError("Global scope excludes projects.")
        if self.updatedAfter and self.updatedBefore and self.updatedAfter >= self.updatedBefore:
            raise ValueError("The start of the date range must precede its end.")
        return self


class MemoryControls(BaseModel):
    model_config = ConfigDict(extra="forbid")

    recallEnabled: bool


class ConversationMemoryControls(MemoryControls):
    projectId: ProjectId | None = None


class ConversationSearchQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText
    projectId: ProjectId | None = None
    limit: int = Field(default=12, ge=1, le=30)


class ConversationMatch(BaseModel):
    conversationId: ConversationId
    title: str
    turnId: UUID
    excerpt: str
    observedAt: datetime
    projectId: ProjectId | None


class SummaryExcerpt(BaseModel):
    turnId: UUID
    userExcerpt: str
    assistantExcerpt: str


class SavedConversationSummary(BaseModel):
    conversationId: ConversationId
    source: Literal["extractive"] = "extractive"
    updatedAt: datetime
    completedTurns: int
    stale: bool
    excerpts: list[SummaryExcerpt]


class RecallPreview(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: SearchText
    conversationId: ConversationId | None = None


class AcceptedWorkSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    artifactIds: list[FeedbackReference] = Field(min_length=1, max_length=4)

    @model_validator(mode="after")
    def distinct_artifacts(self):
        if len(set(self.artifactIds)) != len(self.artifactIds):
            raise ValueError("Select distinct accepted artifacts.")
        return self


class SavedAcceptedWorkSelection(AcceptedWorkSelection):
    artifactIds: list[FeedbackReference] = Field(max_length=4)


class AcceptedWorkState(BaseModel):
    projectId: ProjectId | None
    references: list[ReviewedArtifactReference]


class AcceptedWorkQuestion(AcceptedWorkSelection):
    text: MessageText


class AcceptedWorkReply(BaseModel):
    reply: str
    model: str
    references: list[ReviewedArtifactReference]

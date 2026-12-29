from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.models.provider_configuration import HostedIntegration

ConversationId = Annotated[str, StringConstraints(pattern=r"^chat-[0-9a-f]{32}$")]
MessageText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
]


class SendConversationTurn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requestId: UUID
    conversationId: ConversationId | None = None
    expectedTurns: int = Field(default=0, ge=0, strict=True)
    text: MessageText


class QualifiedConversationRoute(BaseModel):
    """The only fields the local operator needs before opting in."""

    model_config = ConfigDict(extra="forbid")
    integration: HostedIntegration
    provider: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,120}$")
    model: str = Field(pattern=r"^[@a-zA-Z0-9_.:/+-]{1,200}$")


class HomeScreenIdentity(QualifiedConversationRoute):
    screenId: str = Field(pattern=r"^[a-f0-9]{64}$")


class HomeScreenPlan(HomeScreenIdentity):
    status: Literal["ready", "held", "failed", "passed"]
    maximumRequests: Literal[1] = 1
    maxOutputTokens: Literal[160] = 160
    maximumTotalTokens: int = Field(gt=160, le=2304)
    upstreamTimeoutSeconds: float = Field(gt=0, le=30)
    operationTimeoutSeconds: Literal[45] = 45
    attemptTimeoutSeconds: Literal[60] = 60
    system: str = Field(max_length=512)
    maximumCostUsd: Literal[0] = 0
    prompt: str = Field(max_length=512)


class ApproveHomeScreen(HomeScreenIdentity):
    confirmation: Literal["approve_one_synthetic_home_request_at_zero_cost"]


class QualifiedConversationTurn(QualifiedConversationRoute):
    """Explicit, isolated text disclosure. Cannot select a thread or supply history."""

    requestId: UUID
    disclosure: Literal["share-this-message-only"]
    text: MessageText


class ConversationSummary(BaseModel):
    id: ConversationId
    title: str
    updatedAt: datetime


class ConversationTurn(BaseModel):
    id: UUID
    text: str
    reply: str
    model: str
    observedAt: datetime


class ConversationView(ConversationSummary):
    completedTurns: int
    turns: list[ConversationTurn]
    historyTruncated: bool

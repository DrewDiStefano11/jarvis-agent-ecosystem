from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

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
    provider: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,120}$")
    model: str = Field(pattern=r"^[@a-zA-Z0-9_.:/+-]{1,200}$")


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

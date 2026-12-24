from datetime import datetime
from typing import Annotated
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

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

ProjectId = Annotated[str, StringConstraints(min_length=1, max_length=80)]
ConversationRef = Annotated[str, StringConstraints(min_length=1, max_length=80)]
DocumentFormat = Literal["pdf", "docx", "xlsx", "csv", "txt", "md", "json"]
DocumentStatus = Literal["pending", "processing", "ready", "partial", "failed"]


class Document(BaseModel):
    id: UUID
    name: str
    format: DocumentFormat
    mediaType: str
    size: int
    projectId: ProjectId | None
    createdAt: datetime
    status: DocumentStatus
    issue: str | None
    segments: int


class DocumentList(BaseModel):
    documents: list[Document]
    more: bool


class Location(BaseModel):
    page: int | None = None
    section: str | None = None
    worksheet: str | None = None
    rowStart: int | None = None
    rowEnd: int | None = None
    cells: str | None = None


class ExtractedSegment(BaseModel):
    location: Location
    text: str


class Evidence(ExtractedSegment):
    documentId: UUID
    fileName: str
    segment: int


class DocumentSelection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    projectId: ProjectId | None = None
    documentIds: list[UUID] = Field(min_length=1, max_length=6)


class LinkDocuments(DocumentSelection):
    conversationId: ConversationRef


class DocumentQuestion(DocumentSelection):
    conversationId: ConversationRef | None = None
    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)
    ]
    mode: Literal["evidence", "answer"] = "evidence"


class AnswerBlock(BaseModel):
    text: str
    citations: list[int]


class DocumentAnswer(BaseModel):
    evidence: list[Evidence]
    warnings: list[str]
    blocks: list[AnswerBlock] = Field(default_factory=list)
    model: str | None = None

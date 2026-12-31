"""Internal Home research inputs and evidence. Native callers own approval and storage."""

from datetime import datetime
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, field_validator, model_validator

from app.context.security import redact_sensitive_data
from app.model_providers.security import redact_secrets
from app.models.research_retrieval import (
    Digest,
    RetrievalContract,
    RetrievalRequest,
    RetrievedText,
    normalized,
)
from app.models.research_search import SearchQuery


def public_question(value: str) -> str:
    if redact_sensitive_data(value)[1] or redact_secrets(value) != value:
        raise ValueError("Public research text cannot contain recognized credentials")
    return value


class HomeResearchSelection(RetrievalContract):
    question: SearchQuery
    sources: tuple[RetrievalRequest, ...] = Field(min_length=1, max_length=3)

    @model_validator(mode="after")
    def same_native_scope(self):
        public_question(self.question.query)
        urls = [normalized(source.sourceUrl) for source in self.sources]
        if any(len(source.sourceUrl) > 1024 for source in self.sources) or any(
            urlsplit(url).query for url in urls
        ):
            raise ValueError("Research source URLs must fit the public review scope")
        first = self.sources[0]
        if any(
            source.taskId != first.taskId or source.runtimeRunId != first.runtimeRunId
            for source in self.sources
        ):
            raise ValueError("Research sources must belong to the same native run")
        if len(set(urls)) != len(self.sources):
            raise ValueError("Research source URLs must be distinct")
        if len({source.requestId for source in self.sources}) != len(self.sources):
            raise ValueError("Research source request identities must be distinct")
        return self


class ResearchSourceStatus(RetrievalContract):
    request: RetrievalRequest
    status: Literal["retrieved", "unavailable"]
    truncated: bool = False


class ResearchCitation(RetrievalContract):
    sourceUrl: str = Field(max_length=1024)
    finalUrl: str = Field(max_length=1024)
    retrievedAt: datetime
    contentDigest: Digest
    passage: int = Field(ge=1, le=12)
    text: str = Field(min_length=1, max_length=1200)

    @field_validator("retrievedAt")
    @classmethod
    def aware_timestamp(cls, value: datetime) -> datetime:
        return RetrievedText.aware_timestamp(value)

    @field_validator("sourceUrl", "finalUrl")
    @classmethod
    def safe_url(cls, value: str) -> str:
        normalized(value)
        return value


class HomeResearchOutcome(RetrievalContract):
    status: Literal["answered", "insufficient_evidence", "local_model_unavailable"]
    sources: tuple[ResearchSourceStatus, ...] = Field(min_length=1, max_length=3)
    citations: tuple[ResearchCitation, ...] = Field(default=(), max_length=4)

    @model_validator(mode="after")
    def citation_scope(self):
        retrieved = {
            source.request.sourceUrl for source in self.sources if source.status == "retrieved"
        }
        if (self.status == "answered") != bool(self.citations) or any(
            citation.sourceUrl not in retrieved for citation in self.citations
        ):
            raise ValueError("Citations require retrieved evidence for this outcome")
        return self

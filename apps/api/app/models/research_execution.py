"""Native read-only research contracts. No record authorizes import or execution."""

import re
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator, model_validator

from app.context.security import redact_sensitive_data
from app.models.research_search import SearchQuery

Hash = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
Identifier = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,119}$")]
EvidenceFile = Literal[
    "README.md",
    "LICENSE",
    "pyproject.toml",
    "package.json",
    "requirements.txt",
    "Cargo.toml",
    "go.mod",
]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)


class ResearchAuthority(Contract):
    run_id: Identifier
    worker_id: Identifier
    lease_token: SecretStr = Field(repr=False)


class RepositoryPin(Contract):
    repository_id: int = Field(gt=0, strict=True)
    name: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
    commit: str = Field(pattern=r"^[a-f0-9]{40}$")


class ResearchScope(Contract):
    command_id: Identifier
    operation: Literal["bootstrap", "search", "evidence", "source"]
    query: str | None = Field(default=None, min_length=1, max_length=256)
    search_record_id: Hash | None = None
    repository: RepositoryPin | None = None
    files: tuple[EvidenceFile, ...] = Field(default=(), max_length=4)
    source_path: str | None = Field(default=None, max_length=200, exclude_if=lambda v: v is None)
    evaluation_record_id: Hash | None = Field(default=None, exclude_if=lambda v: v is None)

    @model_validator(mode="after")
    def exact_scope(self):
        if len(set(self.files)) != len(self.files):
            raise ValueError("Evidence paths must be distinct")
        if self.operation == "source":
            parts = (self.source_path or "").split("/")
            if (
                self.query
                or self.files
                or self.search_record_id
                or not self.repository
                or not self.evaluation_record_id
                or not 1 <= len(parts) <= 4
                or any(
                    not re.fullmatch(r"[A-Za-z0-9_.-]{1,100}", part)
                    or part in {".", ".."}
                    or part.casefold() == ".git"
                    for part in parts
                )
            ):
                raise ValueError("Source reference requires a reviewed pin and one bounded path")
            return self
        if self.source_path is not None or self.evaluation_record_id is not None:
            raise ValueError("Source reference fields require their distinct operation")
        if self.operation == "search":
            if self.query is None or self.repository or self.files or self.search_record_id:
                raise ValueError("Search requires only an exact query")
            SearchQuery(query=self.query)
            if redact_sensitive_data(self.query)[1]:
                raise ValueError("Sensitive search text is unavailable")
        elif self.operation == "evidence":
            if self.query or not self.repository or not self.files or not self.search_record_id:
                raise ValueError(
                    "Evidence requires an exact discovered repository, commit and files"
                )
        elif self.query or self.repository or self.files or self.search_record_id:
            raise ValueError("Bootstrap authorizes only one anonymous rate observation")
        return self


class ResearchOwner(Contract):
    task_id: Identifier
    run_id: Identifier
    attempt_id: Identifier
    actor_id: Identifier
    worker_id: Identifier
    lease_fingerprint: Hash


class ResearchPlan(Contract):
    owner: ResearchOwner
    scope: ResearchScope
    policy_fingerprint: Hash
    cached_record_id: Hash | None = None
    plan_hash: Hash


class ResearchProgress(Contract):
    record_id: Hash
    plan_hash: Hash
    task_id: Identifier
    operation: Literal["bootstrap", "search", "evidence", "source"]
    step: int = Field(ge=0, le=7)
    complete: bool
    facts: dict[str, Any]
    cached_evaluation_id: Hash | None = None
    intent_id: Hash
    response_digest: Hash | None = None
    cached_record_id: Hash | None = None


class EvaluateRepository(Contract):
    evidence_record_id: Hash
    decision: Literal["reuse", "adapt", "independent", "reject"]
    license_status: Literal["compatible", "incompatible", "unknown"]
    dependencies_reviewed: bool = False
    security_reviewed: bool = False
    reason: str = Field(min_length=3, max_length=2000)

    @model_validator(mode="after")
    def review_is_explicit(self):
        if redact_sensitive_data(self.reason)[1]:
            raise ValueError("Sensitive review text is unavailable")
        if self.decision in {"reuse", "adapt"} and (
            self.license_status != "compatible"
            or not self.dependencies_reviewed
            or not self.security_reviewed
        ):
            raise ValueError("Reuse requires explicit license, dependency and security review")
        return self


class RepositoryEvaluation(Contract):
    evaluation_id: Hash
    task_id: Identifier
    repository: RepositoryPin
    evidence_record_id: Hash
    operator_id: Identifier
    decision: Literal["reuse", "adapt", "independent", "reject"]
    license_status: Literal["compatible", "incompatible", "unknown"]
    dependencies_reviewed: bool
    security_reviewed: bool
    reason: str
    evaluated_at: datetime
    # Operator review is reference evidence, never native import/code authority.
    import_authorized: Literal[False] = False


class PreviewResearch(Contract):
    authority: ResearchAuthority
    scope: ResearchScope


class ApproveResearch(Contract):
    expected_plan_hash: Hash
    valid_for_seconds: int = Field(default=300, ge=1, le=300, strict=True)


class AdvanceResearch(Contract):
    authority: ResearchAuthority
    approval_id: Identifier


class SearchEvaluations(Contract):
    query: str = Field(min_length=1, max_length=128)
    sourceTaskIds: tuple[Identifier, ...] = Field(min_length=1, max_length=4)

    @field_validator("query")
    @classmethod
    def literal_query(cls, value):
        value = value.strip()
        if not value or any(ord(character) < 32 or ord(character) == 127 for character in value):
            raise ValueError("Use bounded literal search text")
        return value

    @field_validator("sourceTaskIds")
    @classmethod
    def distinct_sources(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Search source tasks must be distinct")
        return value

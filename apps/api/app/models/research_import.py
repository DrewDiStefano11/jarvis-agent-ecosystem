"""An operator-approved selection of retained files from one public Git commit."""

from typing import Annotated

from pydantic import Field, field_validator

from app.models.research_execution import Contract, Hash, Identifier, RepositoryPin


class ResearchImportSelection(Contract):
    source_evaluation_ids: tuple[Hash, ...] = Field(min_length=1, max_length=4)

    @field_validator("source_evaluation_ids")
    @classmethod
    def distinct_sorted_ids(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("Source evaluations must be distinct")
        return tuple(sorted(value))


class ResearchImportApproval(ResearchImportSelection):
    expected_plan_hash: Hash


class ResearchImportFile(Contract):
    path: str
    blob: Annotated[str, Field(pattern=r"^[a-f0-9]{40}$")]
    sha256: Hash
    bytes: int = Field(ge=0, le=65536, strict=True)
    evidence_id: Hash


class ResearchImportPlan(Contract):
    task_id: Identifier
    repository: RepositoryPin
    source_evaluation_ids: tuple[Hash, ...]
    license_evaluation_id: Hash
    files: tuple[ResearchImportFile, ...]
    plan_hash: Hash


class ResearchImportReceipt(Contract):
    approval_id: Hash
    operator_id: Identifier
    plan: ResearchImportPlan
    archive_sha256: Hash

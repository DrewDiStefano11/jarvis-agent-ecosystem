"""Redacted review contract for installed-local qualification evidence."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


class LocalQualificationRoleView(BaseModel):
    role: Literal["planner", "coding"]
    qualification: str
    score: float | None
    meets_current_policy: bool
    role_approved: bool = False
    p95_latency_ms: float | None
    input_tokens: int | None
    output_tokens: int | None
    approval: Literal["scheduler_pin", "planner_policy_required", "development_admission_required"]


class LocalQualificationView(BaseModel):
    profile_sha256: str
    provider: str
    model: str
    model_digest: str
    evaluated_at: AwareDatetime
    suite_version: str
    policy_version: str
    staged_for_approval: bool = False
    roles: list[LocalQualificationRoleView]


class ApproveLocalQualification(BaseModel):
    model_config = ConfigDict(extra="forbid")
    profile_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    role: Literal["planner", "coding"]
    confirmation: Literal["approve_exact_local_qualification"]

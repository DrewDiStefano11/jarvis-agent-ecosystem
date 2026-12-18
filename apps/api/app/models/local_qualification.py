"""Redacted review contract for installed-local qualification evidence."""

from typing import Literal

from pydantic import AwareDatetime, BaseModel


class LocalQualificationRoleView(BaseModel):
    role: Literal["planner", "coding"]
    qualification: str
    score: float | None
    meets_current_policy: bool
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
    roles: list[LocalQualificationRoleView]

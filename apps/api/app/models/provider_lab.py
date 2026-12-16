"""Explicit single-run approval for a small set of pinned models."""

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.models.ai_capacity import FreeAllowance
from app.models.groq_acceptance import ApproveGroqAcceptance


class Bootstrap(ApproveGroqAcceptance):
    id: str = Field(min_length=1, max_length=120)


class Target(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    name: Literal["openrouter", "gemini", "cloudflare", "groq", "mistral", "cohere"]
    revision: int = Field(strict=True, ge=1)
    model: str = Field(min_length=1, max_length=200)
    allowance: FreeAllowance | None = None


class Trial(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    id: UUID
    goal: str = Field(min_length=1, max_length=2000)
    targets: list[Target] = Field(min_length=1, max_length=6)
    mode: Literal["prompt", "compare", "connections"]
    approval: Literal["catalog_only", "approve_exact_free_tests"]

    @model_validator(mode="after")
    def bounded(self):
        if len({t.name for t in self.targets}) != len(self.targets) or not self.goal.strip():
            raise ValueError("invalid plan")
        if (self.mode == "connections") != (self.approval == "catalog_only"):
            raise ValueError("approval mismatch")
        if self.mode == "connections" and any(t.allowance for t in self.targets):
            raise ValueError("Unexpected evidence")
        if self.mode != "connections" and not any(t.allowance for t in self.targets):
            raise ValueError("Missing evidence")
        return self


class Observation(BaseModel):
    provider: str
    model: str
    test: str
    status: str
    response: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    latency_ms: float | None = None
    passed: bool | None = None
    retry_after: float | None = None
    models: list[str] | None = None
    remaining_requests: int | None = None
    reset_at: str | None = None


class Report(BaseModel):
    id: str
    goal: str
    status: str
    steps: int
    observations: list[Observation]

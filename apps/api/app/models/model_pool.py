"""Read-only model inventory and source-specific activity observations."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.models.screening_benchmark import LiveScreeningSummary


class ModelActivity(BaseModel):
    source: Literal["native_execution", "manual_test"]
    window_days: Literal[1, 7]
    recorded: int
    succeeded: int
    failed: int
    unsettled: int
    reported_input_tokens: int | None = None
    reported_output_tokens: int | None = None
    estimated_input_tokens: int | None = None
    estimated_output_tokens: int | None = None
    recorded_input_tokens: int | None = None
    recorded_output_tokens: int | None = None
    mean_latency_ms: float | None = None
    latency_samples: int
    last_success_at: datetime | None = None
    last_failure_at: datetime | None = None
    last_rate_limit_at: datetime | None = None


class ModelPoolEntry(BaseModel):
    provider: str
    integration: str | None
    model: str
    kind: Literal["local", "hosted", "unknown"]
    configured: bool = False
    discovered: bool = False
    authenticated_catalog: bool | None = None
    catalog_state: str | None = None
    catalog_checked_at: datetime | None = None
    catalog_available: bool | None = None
    profile_state: str | None = None
    enabled: bool | None = None
    configured_capabilities: list[str] = Field(default_factory=list)
    adapter_capabilities: list[str] = Field(default_factory=list)
    screened_roles: list[str] = Field(default_factory=list)
    screening_passed_at: datetime | None = None
    screening_quality_percent: float | None = None
    latest_live_benchmark: LiveScreeningSummary | None = None
    route_state: Literal["registered", "configured", "excluded", "unknown"] = "unknown"
    route_reason: str
    activity: list[ModelActivity] = Field(default_factory=list)


class ModelPool(BaseModel):
    observed_at: datetime
    entries: list[ModelPoolEntry]
    native_unattributed: list[ModelActivity] | None

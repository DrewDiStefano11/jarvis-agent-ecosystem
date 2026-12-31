"""Operator-facing contract for standardized fixture benchmarks."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

from app.model_providers.contracts import UsageQuality
from app.model_providers.errors import ErrorCategory
from app.models.ai_capacity import (
    AIHubMixManualAllowance,
    CohereManualAllowance,
    FreeAllowance,
    KiloManualAllowance,
    ManualOnlyIntegration,
    SambaNovaManualAllowance,
    TyphoonManualAllowance,
)

ScreeningCategory = Literal[
    "coding", "debugging", "reasoning", "planning", "instruction_following", "trust_boundary"
]
Difficulty = Literal["easy", "intermediate", "difficult"]
FixtureModel = Literal["reference-fixture", "mixed-fixture", "format-fixture"]
CATEGORIES = (
    "coding",
    "debugging",
    "reasoning",
    "planning",
    "instruction_following",
    "trust_boundary",
)
DATASET_VERSION = "jarvis-screening/1"
LIVE_SCREENING_DATASET = "jarvis-screening/2"
LEGACY_LIVE_SCREENING_REQUESTS = 5
LIVE_SCREENING_REQUESTS = 6
GEMINI_JSON_DIAGNOSTIC = "jarvis-gemini-json-diagnostic/1"
GEMINI_JSON_DIAGNOSTIC_MODEL = "gemini-3.5-flash-lite"
GROQ_REASONING_DIAGNOSTIC = "jarvis-groq-low-reasoning/1"
GROQ_REASONING_DIAGNOSTIC_MODEL = "openai/gpt-oss-120b"
LiveDatasetVersion = Literal[
    "jarvis-screening/1",
    "jarvis-screening/2",
    "jarvis-gemini-json-diagnostic/1",
    "jarvis-groq-low-reasoning/1",
]
LIVE_DIAGNOSTICS = {
    GEMINI_JSON_DIAGNOSTIC: ("gemini", GEMINI_JSON_DIAGNOSTIC_MODEL, 2),
    GROQ_REASONING_DIAGNOSTIC: ("groq", GROQ_REASONING_DIAGNOSTIC_MODEL, 1),
}
SCORER_VERSION = "deterministic/1"
LIVE_SCORER_VERSION = "deterministic/2"
ScreeningTimeoutSeconds = Annotated[int, Field(ge=5, le=60)]


class ScreeningConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    models: tuple[FixtureModel, ...] = Field(
        default=("reference-fixture", "mixed-fixture"), min_length=2, max_length=2
    )
    categories: tuple[ScreeningCategory, ...] = Field(
        default=CATEGORIES, min_length=1, max_length=6
    )
    difficulty: Difficulty | None = None
    repetitions: int = Field(default=1, ge=1, le=3, strict=True)
    maximum_attempts: int = Field(default=36, ge=2, le=36, strict=True)
    paid_ceiling_usd: Literal[0] = 0

    @model_validator(mode="after")
    def unique_selections(self):
        if len(set(self.models)) != len(self.models) or len(set(self.categories)) != len(
            self.categories
        ):
            raise ValueError("Select distinct models and categories.")
        return self


class ScreeningTask(BaseModel):
    id: str
    category: ScreeningCategory
    difficulty: Difficulty
    title: str
    domain: str
    instructions: str
    prompt: str
    prompt_version: Literal["1"] = "1"
    output_format: Literal["json_object"] = "json_object"
    capability: Literal["chat"] = "chat"
    maximum_output_tokens: Literal[256] = 256
    timeout_seconds: ScreeningTimeoutSeconds = 5
    weight: Literal[1] = 1
    scoring: str


class ScreeningCheck(BaseModel):
    name: str
    passed: bool
    detail: str


class ScreeningAttempt(BaseModel):
    repetition: int
    response: str | None
    result: str
    checks: list[ScreeningCheck]
    latency_ms: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage_quality: UsageQuality | None = None


class ScreeningTaskResult(BaseModel):
    task_id: str
    quality_percent: float | None
    attempts: list[ScreeningAttempt]


class ScreeningModelResult(BaseModel):
    model: str
    quality_percent: float | None
    successful_responses: int
    failed_responses: int
    tasks: list[ScreeningTaskResult]


class ScreeningComparison(BaseModel):
    run_id: UUID
    dataset_version: Literal["jarvis-screening/1"] = DATASET_VERSION
    scoring_version: Literal["deterministic/1"] = SCORER_VERSION
    source: Literal["fixture"] = "fixture"
    mode: Literal["model_only"] = "model_only"
    provider_requests: Literal[0] = 0
    concurrency: Literal[1] = 1
    temperature: Literal[0] = 0
    created_at: datetime
    config: ScreeningConfig
    tasks: list[ScreeningTask]
    results: list[ScreeningModelResult]


class ScreeningRunSummary(BaseModel):
    run_id: UUID
    dataset_version: str
    scoring_version: str
    created_at: datetime
    config: ScreeningConfig
    quality_percent: dict[FixtureModel, float | None]


class _PrepareIsolatedTest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    provider_name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,120}$")
    expected_revision: int = Field(ge=1, strict=True)
    evidence: (
        FreeAllowance
        | KiloManualAllowance
        | SambaNovaManualAllowance
        | TyphoonManualAllowance
        | CohereManualAllowance
        | AIHubMixManualAllowance
    ) = Field(discriminator="integration", repr=False)
    openrouter_byok_disabled: StrictBool | None = None
    paid_ceiling_usd: Literal[0] = 0


class PrepareLiveScreening(_PrepareIsolatedTest):
    dataset_version: LiveDatasetVersion = LIVE_SCREENING_DATASET


class LiveScreeningPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: UUID
    provider_name: str
    integration: Literal["groq", "gemini", "openrouter", "cloudflare"] | ManualOnlyIntegration
    model: str
    endpoint: str
    expires_at: AwareDatetime
    dataset_version: LiveDatasetVersion = LIVE_SCREENING_DATASET
    scoring_version: Literal["deterministic/1", "deterministic/2"] = LIVE_SCORER_VERSION
    maximum_requests: Literal[1, 2, 5, 6] = 6
    maximum_output_tokens_per_request: Literal[256] = 256
    timeout_seconds_per_request: ScreeningTimeoutSeconds = 5
    paid_ceiling_usd: Literal[0] = 0
    concurrency: Literal[1] = 1
    requests: list[dict] = Field(min_length=1, max_length=6)

    @model_validator(mode="after")
    def match_dataset_bounds(self):
        diagnostic = LIVE_DIAGNOSTICS.get(self.dataset_version)
        if diagnostic:
            expected_requests = diagnostic[2]
        elif self.dataset_version == DATASET_VERSION:
            expected_requests = LEGACY_LIVE_SCREENING_REQUESTS
        else:
            expected_requests = LIVE_SCREENING_REQUESTS
        if self.maximum_requests != expected_requests or len(self.requests) != expected_requests:
            raise ValueError("The request count must match the selected dataset.")
        if diagnostic and (self.integration, self.model) != diagnostic[:2]:
            raise ValueError("The diagnostic requires the exact supported provider and model.")
        return self


class PreparedLiveScreening(BaseModel):
    plan: LiveScreeningPlan
    plan_hash: str
    plan_signature: str


class ExecuteLiveScreening(PrepareLiveScreening):
    run_id: UUID
    expires_at: AwareDatetime
    expected_plan_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    plan_signature: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    confirmation: Literal["approve_exact_live_screening_at_zero_cost"]


class LiveScreeningResult(BaseModel):
    plan: LiveScreeningPlan
    plan_hash: str
    source: Literal["provider"] = "provider"
    mode: Literal["model_only"] = "model_only"
    started_at: AwareDatetime
    tasks: list[ScreeningTask]
    result: ScreeningModelResult
    failure_categories: dict[str, str]


LiveScreeningState = Literal["running", "completed", "partial", "interrupted"]


class LiveScreeningSummary(BaseModel):
    run_id: UUID
    provider_name: str
    integration: Literal["groq", "gemini", "openrouter", "cloudflare"] | ManualOnlyIntegration
    model: str
    dataset_version: str
    scoring_version: str
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    status: LiveScreeningState
    quality_percent: float | None = None


class LiveScreeningRecord(BaseModel):
    summary: LiveScreeningSummary
    report: LiveScreeningResult | None = None


class PrepareManualModelTest(_PrepareIsolatedTest):
    prompt: str = Field(min_length=1, max_length=2000, repr=False)

    @model_validator(mode="after")
    def require_prompt(self):
        if not self.prompt.strip():
            raise ValueError("Enter a prompt.")
        return self


class ManualModelTestPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: UUID
    provider_name: str
    integration: Literal["groq", "gemini", "openrouter"] | ManualOnlyIntegration
    model: str
    endpoint: str
    expires_at: AwareDatetime
    maximum_requests: Literal[1] = 1
    maximum_output_tokens_per_request: Literal[256] = 256
    timeout_seconds_per_request: ScreeningTimeoutSeconds
    paid_ceiling_usd: Literal[0] = 0
    concurrency: Literal[1] = 1


class PreparedManualModelTest(BaseModel):
    plan: ManualModelTestPlan
    plan_hash: str
    plan_signature: str


class ExecuteManualModelTest(PrepareManualModelTest):
    run_id: UUID
    expires_at: AwareDatetime
    expected_plan_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    plan_signature: str = Field(pattern=r"^[a-f0-9]{64}$", repr=False)
    confirmation: Literal["approve_exact_manual_model_test_at_zero_cost"]


class ManualModelTestMeasurement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    latency_ms: float = Field(ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    usage_quality: UsageQuality = UsageQuality.UNKNOWN
    error_category: ErrorCategory | None = None


class ManualModelTestResult(ManualModelTestMeasurement):
    provider_name: str
    model: str
    response: str | None = Field(default=None, max_length=8192)


class ManualModelTestSummary(BaseModel):
    run_id: UUID
    provider_name: str
    integration: Literal["groq", "gemini", "openrouter"] | ManualOnlyIntegration
    model: str
    started_at: AwareDatetime
    finished_at: AwareDatetime | None = None
    status: Literal["running", "completed", "failed", "interrupted"]
    measurement: ManualModelTestMeasurement | None = None

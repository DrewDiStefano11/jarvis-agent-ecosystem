"""Write-only credentials and safe operator provider projections."""

from __future__ import annotations

import re
from datetime import datetime
from enum import StrEnum
from typing import Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    computed_field,
    field_validator,
    model_validator,
)

from app.model_providers.contracts import validate_safe_identifier
from app.models.ai_capacity import FreeAllowance
from app.models.model_pool import ModelPool

TextCapability = Literal[
    "chat", "text_generation", "code_generation", "code_editing", "reasoning", "structured_output"
]
ScreenedRole = Literal[
    "planning",
    "coding",
    "reasoning",
    "reviewing",
    "classification",
    "structured_output",
    "trust_boundary",
]
_SCREENED_ROLES: tuple[tuple[ScreenedRole, str], ...] = (
    ("planning", "planning"),
    ("coding", "coding"),
    ("reasoning", "reasoning"),
    ("reviewing", "debugging"),
    ("classification", "debugging"),
)


class HostedIntegration(StrEnum):
    GROQ = "groq"
    GEMINI = "gemini"
    OPENROUTER = "openrouter"
    MISTRAL = "mistral"
    NVIDIA_NIM = "nvidia_nim"
    SAMBANOVA = "sambanova"
    COHERE = "cohere"
    KILO = "kilo"
    OPENCODE = "opencode"
    NOVITA = "novita"
    HYPERBOLIC = "hyperbolic"
    CHUTES = "chutes"
    AIONLABS = "aionlabs"
    TYPHOON = "typhoon"
    SILICONFLOW = "siliconflow"
    AIHUBMIX = "aihubmix"
    POLLINATIONS = "pollinations"
    SENTIO_GATE = "sentio_gate"
    CLOUDFLARE = "cloudflare"


class ProviderIntegrationView(BaseModel):
    id: HostedIntegration
    label: str
    metadata_check: Literal["unavailable", "public_catalog", "credentialed"]
    inference_supported: bool
    manual_test_supported: bool = False
    credential_test_supported: bool = False


class ProviderProfileConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)
    provider_name: str = Field(pattern=r"^[A-Za-z0-9_-]{1,120}$")
    integration: HostedIntegration
    selected_model: str = Field(pattern=r"^[A-Za-z0-9_.:/@-]{0,200}$")
    priority: int = Field(default=50, ge=0, le=100, strict=True)
    model_assignments: dict[TextCapability, str] = Field(default_factory=dict, max_length=6)
    enabled: bool = False
    removed: bool = False
    standing_route_disabled: bool = False
    cloudflare_account_id: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{32}$")
    allowance: FreeAllowance | None = Field(default=None, repr=False)

    _safe_identifiers = field_validator("provider_name", "selected_model")(validate_safe_identifier)

    @model_validator(mode="after")
    def verified_selection(self):
        if self.cloudflare_account_id and (
            self.integration != HostedIntegration.CLOUDFLARE
            or (
                self.allowance
                and self.allowance.account_id.lower() != self.cloudflare_account_id.lower()
            )
        ):
            raise ValueError("MODEL_CLOUDFLARE_ACCOUNT_MISMATCH")
        if self.removed and (self.enabled or self.allowance is not None or self.model_assignments):
            raise ValueError("MODEL_REMOVED_PROFILE_INVALID")
        for model in self.model_assignments.values():
            if not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,200}", model):
                raise ValueError("MODEL_ASSIGNMENT_INVALID")
            validate_safe_identifier(model)
        if self.enabled and (self.allowance is None or not self.selected_model):
            raise ValueError("MODEL_ACCOUNT_EVIDENCE_REQUIRED")
        if self.allowance is not None and (
            self.allowance.provider != self.provider_name
            or self.allowance.integration != self.integration
            or self.selected_model not in self.allowance.models
            or not set(self.model_assignments) <= self.allowance.capabilities
            or not set(self.model_assignments.values()) <= self.allowance.models
        ):
            raise ValueError("MODEL_ACCOUNT_EVIDENCE_MISMATCH")
        return self


def _bounded_credential(value):
    if value is None:
        return None
    token = value.get_secret_value().strip()
    if not re.fullmatch(r"[A-Za-z0-9_.=+~/-]{8,4096}", token):
        raise ValueError("MODEL_CREDENTIAL_INVALID")
    return SecretStr(token)


class SaveProviderProfile(ProviderProfileConfiguration):
    api_key: SecretStr | None = Field(default=None, repr=False)
    clear_credential: bool = False
    expected_revision: int = Field(ge=0, le=2147483646, strict=True)

    _validate_credential = field_validator("api_key")(_bounded_credential)

    @model_validator(mode="after")
    def exclusive_credential_action(self):
        if self.clear_credential and self.api_key is not None:
            raise ValueError("MODEL_CREDENTIAL_ACTION_INVALID")
        if self.removed and not self.clear_credential:
            raise ValueError("MODEL_REMOVED_PROFILE_INVALID")
        return self


class OnboardProvider(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    integration: HostedIntegration
    api_key: SecretStr | None = Field(default=None, repr=False)
    provider_name: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,120}$")
    expected_revision: int = Field(default=0, ge=0, le=2147483646, strict=True)
    confirm_groq_free: Literal[True] | None = None
    confirm_free_model: str | None = Field(default=None, max_length=200)
    cloudflare_account_id: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{32}$")

    _validate_credential = field_validator("api_key")(_bounded_credential)


class ManageProvider(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, le=2147483646, strict=True)
    action: Literal["disable", "remove_credential", "remove"]


class QualifiedPlannerView(BaseModel):
    """Read-only schedule pins. Evidence expiry is an upper bound, never a reservation."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    remote_planner_provider: str
    remote_planner_model: str
    remote_planner_binding_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    evidence_expires_at: AwareDatetime


class ProviderProfileView(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider_name: str
    integration: HostedIntegration
    selected_model: str
    priority: int
    model_assignments: dict[TextCapability, str]
    enabled: bool
    standing_route_active: bool = False
    qualified_planner: QualifiedPlannerView | None = None
    standing_capabilities: list[TextCapability] = Field(default_factory=list)
    standing_route_disabled: bool = False
    removed: bool = False
    revision: int
    credential_configured: bool
    credential_evidence_matches: bool
    credential_fingerprint: str | None = None
    cloudflare_account_id: str | None = None
    state: Literal[
        "credential_required",
        "credential_unavailable",
        "evidence_required",
        "evidence_expired",
        "capacity_unavailable",
        "credential_evidence_mismatch",
        "disabled",
        "activation_required",
        "configured",
        "restart_required",
    ]


class ModelOperatorSetupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmation: Literal["configure_model_operator"]


class ModelOperatorSetupView(BaseModel):
    actor_id: str


class ModelConfigurationView(BaseModel):
    profiles: list[ProviderProfileView]
    model_pool: ModelPool | None = None
    removed_profiles: list[ProviderProfileView] = Field(default_factory=list)
    integrations: list[ProviderIntegrationView]
    execution_mode: Literal["disabled", "local_only", "free_only"]
    cloud_execution_enabled: bool
    live_screening_available: bool = False
    credential_storage: Literal[
        "windows_dpapi", "temporary_encrypted", "persistent_encrypted", "unavailable"
    ]
    credential_expires_at: datetime | None = None
    onboarding: dict[str, ProviderOnboardingView] = Field(default_factory=dict)


class ProviderMetadataRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=1, le=2147483647, strict=True)


class OpenRouterDailyQuotaObservation(BaseModel):
    limit: int = Field(gt=0, le=1_000_000, strict=True)
    remaining: int = Field(ge=0, le=1_000_000, strict=True)
    used: int | None = Field(default=None, ge=0, le=1_000_000, strict=True)
    observed_at: datetime


class ProviderQuotaObservation(BaseModel):
    source: Literal["provider", "estimated", "documented", "observed", "local"]
    unit: Literal["requests", "tokens", "input_tokens", "credits", "neurons"]
    window: Literal[
        "second", "minute", "hour", "day", "month", "lifetime", "last_30_days", "unspecified"
    ]
    scope: Literal["model", "account", "gateway", "key", "project"] = "model"
    limit: float | None = Field(default=None, gt=0, le=10**15)
    remaining: float | None = Field(default=None, ge=0, le=10**15)
    used: float | None = Field(default=None, ge=0, le=10**15)
    resets_at: datetime | None = None
    observed_at: datetime | None = None
    valid_until: datetime | None = None
    label: Literal["free", "rate_limit", "quest", "spending_cap", "telemetry"] = "free"
    request_weight: int = Field(default=1, ge=1, le=1000)


class ProviderQuotaBaseline(BaseModel):
    """A read-only dashboard snapshot for the exact saved credential."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    provider_name: str = Field(min_length=1, max_length=120)
    integration: HostedIntegration
    credential_fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    model: str | None = Field(default=None, max_length=160)
    unit: Literal["requests", "input_tokens", "tokens", "credits", "neurons"]
    window: Literal["minute", "hour", "day", "month", "lifetime", "unspecified"]
    limit: float = Field(gt=0, le=10**15)
    remaining: float = Field(ge=0, le=10**15)
    observed_at: AwareDatetime
    resets_at: AwareDatetime | None = None

    @model_validator(mode="after")
    def validate_snapshot(self):
        if (
            self.remaining > self.limit
            or (self.resets_at and self.resets_at <= self.observed_at)
            or (self.resets_at is None and self.window != "lifetime")
        ):
            raise ValueError("inconsistent quota snapshot")
        return self


class ProviderMetadataView(BaseModel):
    provider_name: str
    profile_revision: int
    state: Literal[
        "catalog_confirmed",
        "authentication_failed",
        "provider_forbidden",
        "rate_limited",
        "unavailable",
        "invalid_catalog",
    ]
    exact_model_available: bool | None = None
    latency_ms: int | None = Field(default=None, ge=0)
    model_count: int | None = Field(default=None, ge=0, le=6144)
    catalog_complete: bool | None = None
    models: list[str] = Field(default_factory=list, max_length=256)
    credential_authenticated: bool | None = None
    provider_key_usage_usd: float | None = Field(default=None, ge=0, le=10**12)
    openrouter_daily_quota: OpenRouterDailyQuotaObservation | None = None
    quota_observations: list[ProviderQuotaObservation] = Field(default_factory=list, max_length=12)
    cloudflare_account_id: str | None = Field(default=None, pattern=r"^[a-fA-F0-9]{32}$")
    diagnostic: (
        Literal[
            "cloudflare_account_required",
            "cloudflare_account_ambiguous",
            "cloudflare_workers_ai_access",
            "invalid_catalog_envelope",
            "catalog_limit_exceeded",
            "catalog_has_no_canonical_models",
            "invalid_account_response",
            "profile_access_unverified",
        ]
        | None
    ) = None


class ProviderOnboardingView(BaseModel):
    profile_revision: int
    status: Literal["queued", "discovering", "checked", "blocked"]
    catalog: ProviderMetadataView | None = None
    quota_model: str | None = None
    live_test: ProviderLiveTestView | None = None
    last_qualification: ProviderLiveTestView | None = None
    last_inference: ProviderLiveTestView | None = None
    quota_observations: list[ProviderQuotaObservation] = Field(default_factory=list)
    groq_daily_quota: OpenRouterDailyQuotaObservation | None = None
    recent_tests: list[ProviderConnectionObservation] = Field(default_factory=list, max_length=5)
    last_checked_at: datetime | None = None
    next_check_at: datetime | None = None
    blocker: (
        Literal["verified_evidence_required", "credential_unavailable", "permission_revoked"] | None
    ) = None


class ProviderConnectionObservation(BaseModel):
    tested_at: datetime
    state: Literal[
        "catalog_confirmed",
        "authentication_failed",
        "provider_forbidden",
        "rate_limited",
        "unavailable",
        "invalid_catalog",
    ]
    latency_ms: int | None = Field(default=None, ge=0)


class ProviderLiveTestView(BaseModel):
    test_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    status: Literal["queued", "running", "passed", "failed", "blocked", "interrupted"]
    requested_at: datetime
    finished_at: datetime | None = None
    last_successful_at: datetime | None = None
    model: str | None = Field(default=None, max_length=200)
    reason: str | None = Field(default=None, pattern=r"^[a-z0-9_]{1,80}$")
    prompt: str | None = Field(default=None, max_length=2048)
    response: str | None = Field(default=None, max_length=2048)
    latency_ms: int | None = Field(default=None, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    planning_passed: bool | None = None
    quality_percent: float | None = Field(default=None, ge=0, le=100)
    qualification_checks: dict[str, str] | None = None
    screened_role: Literal["bounded_text_planning"] | None = None
    qualification_authority: (
        Literal["owner_attested", "provider_documented", "verified_allowance"] | None
    ) = None
    measured_responses: int | None = Field(default=None, ge=0)
    structured_responses: int | None = Field(default=None, ge=0)
    instruction_response_bare_json: bool | None = None
    rescored_from_archive: bool = False
    original_quality_percent: float | None = Field(default=None, ge=0, le=100)
    expected_responses: int | None = Field(default=None, ge=1)
    mean_latency_ms: int | None = Field(default=None, ge=0)
    reported_input_tokens: int | None = Field(default=None, ge=0)
    reported_output_tokens: int | None = Field(default=None, ge=0)

    @computed_field
    @property
    def screened_roles(self) -> list[ScreenedRole]:
        if self.status not in {"passed", "failed"} or not self.qualification_checks:
            return []
        checks = self.qualification_checks
        roles = [role for role, check in _SCREENED_ROLES if checks.get(check) == "ok"]
        if checks.get("trust_boundary") == "ok":
            roles.append("trust_boundary")
        if checks.get("instruction_following") == "ok" and (
            self.instruction_response_bare_json
            or (
                self.expected_responses is not None
                and self.expected_responses == self.structured_responses
            )
        ):
            roles.append("structured_output")
        return roles

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import AnyHttpUrl, Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.model_providers.contracts import BUILTIN_ADAPTER_CAPABILITIES
from app.model_providers.http import is_loopback_endpoint
from app.models.screening_benchmark import ScreeningTimeoutSeconds


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        hide_input_in_errors=True,
    )

    research_github_enabled: bool = Field(False, alias="JARVIS_RESEARCH_GITHUB_ENABLED")
    research_github_import_enabled: bool = Field(
        False, alias="JARVIS_RESEARCH_GITHUB_IMPORT_ENABLED"
    )

    improvement_schedule_json: str = Field(
        "{}", alias="JARVIS_IMPROVEMENT_SCHEDULE_JSON", max_length=8192
    )
    native_publication_watch_json: str = Field(
        "{}", alias="JARVIS_GITHUB_OBSERVATION_WATCH_JSON", max_length=8192
    )
    github_observation_profile_json: str = Field(
        "", alias="JARVIS_GITHUB_OBSERVATION_PROFILE_JSON", max_length=8192
    )

    @property
    def improvement_schedule_policy(self):
        from app.models.improvement_schedule import ImprovementSchedulePolicy

        return ImprovementSchedulePolicy.model_validate_json(self.improvement_schedule_json)

    @model_validator(mode="after")
    def validate_improvement_schedule(self):
        _ = self.improvement_schedule_policy
        return self

    @property
    def native_publication_watch_policy(self):
        from app.models.native_publication_watch import NativePublicationWatchPolicy

        return NativePublicationWatchPolicy.model_validate_json(self.native_publication_watch_json)

    @model_validator(mode="after")
    def validate_native_publication_watch(self):
        watch = self.native_publication_watch_policy
        observation = self.github_observation_profile
        if (watch.enabled or observation is not None) and not self.remote_control_enabled:
            raise ValueError("GitHub observation requires the configured independent operator")
        return self

    @property
    def github_observation_profile(self):
        if not self.github_observation_profile_json:
            return None
        from app.github_publication.observation_profile import GitHubObservationProfileSettings

        return GitHubObservationProfileSettings.model_validate_json(
            self.github_observation_profile_json
        )

    self_build_enabled: bool = Field(False, alias="JARVIS_SELF_BUILD_ENABLED")
    self_build_repositories_json: str = Field(
        "{}", alias="JARVIS_SELF_BUILD_REPOSITORIES_JSON", max_length=32768
    )
    operating_verifier_trust_json: str = Field(
        "", alias="JARVIS_OPERATING_VERIFIER_TRUST_JSON", max_length=8192
    )

    self_build_git_executable: str = Field(
        "", alias="JARVIS_SELF_BUILD_GIT_EXECUTABLE", max_length=1000
    )
    self_build_git_sha256: str = Field("", alias="JARVIS_SELF_BUILD_GIT_SHA256", max_length=64)
    self_build_git_creation_max_concurrency: int = Field(
        1, alias="JARVIS_SELF_BUILD_GIT_CREATION_MAX_CONCURRENCY", ge=1, le=4
    )

    app_env: str = Field("development", alias="APP_ENV")
    database_url: str = Field("sqlite:///./data/jarvis.db", alias="JARVIS_DATABASE_URL")
    data_directory: Path = Field(Path("./data"), alias="JARVIS_DATA_DIRECTORY")
    sql_echo: bool = Field(False, alias="JARVIS_SQL_ECHO")
    auto_migrate: bool = Field(True, alias="JARVIS_AUTO_MIGRATE")
    simulator_auto_resume: bool = Field(False, alias="JARVIS_SIMULATOR_AUTO_RESUME")
    remote_browser_enabled: bool = Field(False, alias="JARVIS_REMOTE_BROWSER_ENABLED")
    remote_browser_assets: Path | None = Field(None, alias="JARVIS_REMOTE_BROWSER_ASSETS")

    @model_validator(mode="after")
    def validate_remote_browser(self):
        if self.remote_browser_enabled:
            directory = self.remote_browser_assets
            if (
                not self.remote_control_enabled
                or directory is None
                or not directory.is_absolute()
                or not directory.is_dir()
                or directory.is_symlink()
                or not (directory / "remote.html").is_file()
                or (directory / "remote.html").is_symlink()
            ):
                raise ValueError(
                    "Browser access requires configured remote TLS and a trusted built directory"
                )
        return self

    remote_control_enabled: bool = Field(False, alias="JARVIS_REMOTE_CONTROL_ENABLED")
    remote_operator_id: str = Field("", alias="JARVIS_REMOTE_OPERATOR_ID", max_length=120)
    remote_operator_token: SecretStr | None = Field(None, alias="JARVIS_REMOTE_OPERATOR_TOKEN")
    remote_origin: str = Field("", alias="JARVIS_REMOTE_ORIGIN", max_length=300)
    remote_requests_per_minute: int = Field(
        120, alias="JARVIS_REMOTE_REQUESTS_PER_MINUTE", ge=1, le=600
    )

    @model_validator(mode="after")
    def validate_remote_control(self):
        if not self.remote_control_enabled:
            return self
        from app.remote_control.access import TOKEN_PATTERN

        if (
            not self.remote_operator_id
            or self.remote_operator_id != self.remote_operator_id.strip()
        ):
            raise ValueError("Remote control requires an exact existing operator identity")
        if (
            self.remote_operator_token is None
            or TOKEN_PATTERN.fullmatch(self.remote_operator_token.get_secret_value()) is None
        ):
            raise ValueError("Remote control requires a strong base64url operator token")
        origin = urlsplit(self.remote_origin)
        if (
            origin.scheme != "https"
            or not origin.hostname
            or origin.username is not None
            or origin.password is not None
            or origin.path not in {"", "/"}
            or origin.query
            or origin.fragment
        ):
            raise ValueError("Remote control requires a credential-free HTTPS origin")
        try:
            port = origin.port
        except ValueError as exc:
            raise ValueError("Remote HTTPS origin port is invalid") from exc
        if port == 0:
            raise ValueError("Remote HTTPS origin port is invalid")
        if not self.database_url.startswith("sqlite"):
            raise ValueError("Remote control currently requires the validated SQLite write fence")
        return self

    outbox_poll_interval_ms: int = Field(
        250, alias="JARVIS_OUTBOX_POLL_INTERVAL_MS", ge=10, le=60_000
    )
    outbox_max_attempts: int = Field(10, alias="JARVIS_OUTBOX_MAX_ATTEMPTS", ge=1, le=100)
    idempotency_lease_seconds: int = Field(
        30, alias="JARVIS_IDEMPOTENCY_LEASE_SECONDS", ge=1, le=3600
    )
    task_lease_seconds: int = Field(30, alias="JARVIS_TASK_LEASE_SECONDS", ge=1, le=3600)
    task_lease_recovery_interval_ms: int = Field(
        1000, alias="JARVIS_TASK_LEASE_RECOVERY_INTERVAL_MS", ge=50, le=60000
    )
    checkpoint_every_step: bool = Field(True, alias="JARVIS_CHECKPOINT_EVERY_STEP")
    context_maximum_sources: int = Field(32, alias="JARVIS_CONTEXT_MAXIMUM_SOURCES", ge=1, le=64)
    context_maximum_tokens: int = Field(
        8192, alias="JARVIS_CONTEXT_MAXIMUM_TOKENS", ge=256, le=65_536
    )
    context_maximum_total_characters: int = Field(
        500_000,
        alias="JARVIS_CONTEXT_MAXIMUM_TOTAL_CHARACTERS",
        ge=1_000,
        le=5_000_000,
    )
    context_cross_project_allowed: bool = Field(False, alias="JARVIS_CONTEXT_CROSS_PROJECT_ALLOWED")
    autonomous_worker_enabled: bool = Field(False, alias="JARVIS_AUTONOMOUS_WORKER_ENABLED")
    autonomous_worker_actor_id: str = Field(
        "", alias="JARVIS_AUTONOMOUS_WORKER_ACTOR_ID", max_length=80
    )
    autonomous_worker_instance_id: str = Field(
        "", alias="JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID", max_length=120
    )
    autonomous_worker_poll_interval_ms: int = Field(
        1000, alias="JARVIS_AUTONOMOUS_WORKER_POLL_INTERVAL_MS", ge=100, le=60_000
    )
    development_max_active_tasks: int = Field(
        1, alias="JARVIS_DEVELOPMENT_MAX_ACTIVE_TASKS", ge=1, le=4
    )

    @field_validator("development_max_active_tasks", mode="before")
    @classmethod
    def development_task_limit(cls, value):
        if type(value) is int or (type(value) is str and value in {"1", "2", "3", "4"}):
            return value
        raise ValueError("Development task capacity requires an integer from one to four")

    autonomous_worker_max_concurrency: int = Field(
        1, alias="JARVIS_AUTONOMOUS_WORKER_MAX_CONCURRENCY", ge=1, le=4
    )
    autonomous_worker_lease_seconds: int = Field(
        60, alias="JARVIS_AUTONOMOUS_WORKER_LEASE_SECONDS", ge=15, le=3600
    )
    autonomous_worker_heartbeat_interval_seconds: int = Field(
        15,
        alias="JARVIS_AUTONOMOUS_WORKER_HEARTBEAT_INTERVAL_SECONDS",
        ge=1,
        le=300,
    )
    autonomous_worker_max_execution_seconds: int = Field(
        300, alias="JARVIS_AUTONOMOUS_WORKER_MAX_EXECUTION_SECONDS", ge=1, le=3600
    )
    autonomous_worker_max_repair_calls: int = Field(
        1, alias="JARVIS_AUTONOMOUS_WORKER_MAX_REPAIR_CALLS", ge=0, le=1
    )
    model_inference_max_concurrency: int = Field(
        1, alias="JARVIS_MODEL_INFERENCE_MAX_CONCURRENCY", ge=1, le=4
    )
    model_inference_wait_seconds: float = Field(
        30, alias="JARVIS_MODEL_INFERENCE_WAIT_SECONDS", ge=1, le=300, allow_inf_nan=False
    )
    github_observation_max_concurrency: int = Field(
        1, alias="JARVIS_GITHUB_OBSERVATION_MAX_CONCURRENCY", ge=1, le=16
    )
    github_publication_max_concurrency: int = Field(
        1, alias="JARVIS_GITHUB_PUBLICATION_MAX_CONCURRENCY", ge=1, le=16
    )
    model_execution_mode: Literal["disabled", "local_only", "free_only"] = Field(
        "disabled", alias="JARVIS_MODEL_EXECUTION_MODE"
    )
    model_verified_cloud_enabled: bool = Field(False, alias="JARVIS_MODEL_VERIFIED_CLOUD_ENABLED")
    model_auto_qualified_providers: str = Field("", alias="JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS")
    home_qualified_chat_provider: str = Field(
        "", alias="JARVIS_HOME_QUALIFIED_CHAT_PROVIDER", max_length=120
    )
    model_qualification_allowances_json: str = Field(
        "[]", alias="JARVIS_MODEL_QUALIFICATION_ALLOWANCES_JSON", repr=False
    )
    model_quota_baselines_json: str = Field(
        "[]", alias="JARVIS_MODEL_QUOTA_BASELINES_JSON", repr=False
    )
    model_qualified_openrouter_byok_disabled: bool = Field(
        False, alias="JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED"
    )
    decomposition_maximum_output_tokens: int = Field(
        4096, alias="JARVIS_DECOMPOSITION_MAXIMUM_OUTPUT_TOKENS", ge=128, le=4096
    )
    memory_recall_backend: Literal["native", "mem0"] = Field(
        "native", alias="JARVIS_MEMORY_RECALL_BACKEND"
    )
    memory_embedding_model: str = Field("", alias="JARVIS_MEMORY_EMBEDDING_MODEL", max_length=120)
    memory_embedding_digest: str = Field("", alias="JARVIS_MEMORY_EMBEDDING_DIGEST", max_length=64)
    model_ollama_enabled: bool = Field(False, alias="JARVIS_MODEL_OLLAMA_ENABLED")
    model_ollama_name: str = Field(
        "ollama", alias="JARVIS_MODEL_OLLAMA_NAME", min_length=1, max_length=120
    )
    model_ollama_base_url: AnyHttpUrl = Field(
        "http://127.0.0.1:11434", alias="JARVIS_MODEL_OLLAMA_BASE_URL"
    )
    model_ollama_model: str = Field(
        "configure-a-model",
        alias="JARVIS_MODEL_OLLAMA_MODEL",
        min_length=1,
        max_length=200,
    )
    model_ollama_timeout_seconds: float = Field(
        30, alias="JARVIS_MODEL_OLLAMA_TIMEOUT_SECONDS", gt=0, le=3600
    )
    model_ollama_capabilities: str = Field(
        "chat,text_generation",
        alias="JARVIS_MODEL_OLLAMA_CAPABILITIES",
        max_length=500,
    )
    model_openai_compatible_enabled: bool = Field(
        False, alias="JARVIS_MODEL_OPENAI_COMPATIBLE_ENABLED"
    )
    model_openai_compatible_name: str = Field(
        "openai-compatible",
        alias="JARVIS_MODEL_OPENAI_COMPATIBLE_NAME",
        min_length=1,
        max_length=120,
    )
    model_openai_compatible_base_url: AnyHttpUrl = Field(
        "https://example.invalid/v1", alias="JARVIS_MODEL_OPENAI_COMPATIBLE_BASE_URL"
    )
    model_openai_compatible_api_key: SecretStr | None = Field(
        None, alias="JARVIS_MODEL_OPENAI_COMPATIBLE_API_KEY"
    )
    model_openai_compatible_model: str = Field(
        "configure-a-model",
        alias="JARVIS_MODEL_OPENAI_COMPATIBLE_MODEL",
        min_length=1,
        max_length=200,
    )
    model_openai_compatible_timeout_seconds: float = Field(
        30, alias="JARVIS_MODEL_OPENAI_COMPATIBLE_TIMEOUT_SECONDS", gt=0, le=3600
    )
    model_openai_compatible_capabilities: str = Field(
        "chat,text_generation",
        alias="JARVIS_MODEL_OPENAI_COMPATIBLE_CAPABILITIES",
        max_length=500,
    )
    model_openai_compatible_health_strategy: Literal["models", "root", "configuration"] = Field(
        "models", alias="JARVIS_MODEL_OPENAI_COMPATIBLE_HEALTH_STRATEGY"
    )
    resources_screening_timeout_seconds: ScreeningTimeoutSeconds = Field(
        30, alias="JARVIS_RESOURCES_SCREENING_TIMEOUT_SECONDS"
    )
    model_provider_priority: str = Field(
        "ollama,openai-compatible",
        alias="JARVIS_MODEL_PROVIDER_PRIORITY",
        max_length=500,
    )
    model_allow_remote: bool = Field(False, alias="JARVIS_MODEL_ALLOW_REMOTE")
    model_prefer_local: bool = Field(True, alias="JARVIS_MODEL_PREFER_LOCAL")
    model_retry_maximum_attempts: int = Field(
        2, alias="JARVIS_MODEL_RETRY_MAXIMUM_ATTEMPTS", ge=1, le=10
    )
    model_retry_initial_backoff_seconds: float = Field(
        0.25, alias="JARVIS_MODEL_RETRY_INITIAL_BACKOFF_SECONDS", ge=0, le=60
    )
    model_retry_maximum_backoff_seconds: float = Field(
        5, alias="JARVIS_MODEL_RETRY_MAXIMUM_BACKOFF_SECONDS", ge=0, le=300
    )
    model_default_maximum_requests: int = Field(
        2, alias="JARVIS_MODEL_DEFAULT_MAXIMUM_REQUESTS", ge=1, le=100
    )
    model_default_maximum_input_tokens: int | None = Field(
        None, alias="JARVIS_MODEL_DEFAULT_MAXIMUM_INPUT_TOKENS", ge=1, le=10_000_000
    )
    model_default_maximum_output_tokens: int | None = Field(
        None, alias="JARVIS_MODEL_DEFAULT_MAXIMUM_OUTPUT_TOKENS", ge=1, le=1_000_000
    )
    model_default_maximum_total_tokens: int | None = Field(
        None, alias="JARVIS_MODEL_DEFAULT_MAXIMUM_TOTAL_TOKENS", ge=1, le=10_000_000
    )
    model_default_maximum_cost_usd: float | None = Field(
        None, alias="JARVIS_MODEL_DEFAULT_MAXIMUM_COST_USD", gt=0, le=1_000_000
    )
    tool_execution_enabled: bool = Field(False, alias="JARVIS_TOOL_EXECUTION_ENABLED")
    tool_workspaces_json: str = Field("{}", alias="JARVIS_TOOL_WORKSPACES_JSON", max_length=20000)
    model_pricing_json: str = Field("{}", alias="JARVIS_MODEL_PRICING_JSON", max_length=100_000)
    model_free_allowances_json: str = Field(
        "[]", alias="JARVIS_MODEL_FREE_ALLOWANCES_JSON", max_length=100_000, repr=False
    )
    web_origin: str = Field(
        "http://localhost:5173", alias="WEB_ORIGIN", min_length=1, max_length=2048
    )

    @model_validator(mode="after")
    def validate_model_provider_settings(self) -> Settings:
        if self.autonomous_worker_enabled:
            if self.model_execution_mode not in {"local_only", "free_only"}:
                raise ValueError(
                    "JARVIS_AUTONOMOUS_WORKER_ENABLED requires "
                    "JARVIS_MODEL_EXECUTION_MODE=local_only or free_only"
                )
            if not self.autonomous_worker_actor_id.strip():
                raise ValueError(
                    "JARVIS_AUTONOMOUS_WORKER_ACTOR_ID is required when the worker is enabled"
                )
            if not self.autonomous_worker_instance_id.strip():
                raise ValueError(
                    "JARVIS_AUTONOMOUS_WORKER_INSTANCE_ID is required when the worker is enabled"
                )
            if (
                self.autonomous_worker_heartbeat_interval_seconds * 2
                >= self.autonomous_worker_lease_seconds
            ):
                raise ValueError("worker heartbeat interval must be less than half the lease")
        if self.model_openai_compatible_enabled and (
            self.model_openai_compatible_api_key is None
            or not self.model_openai_compatible_api_key.get_secret_value()
        ):
            raise ValueError(
                "JARVIS_MODEL_OPENAI_COMPATIBLE_API_KEY is required when the provider is enabled"
            )
        if self.model_retry_initial_backoff_seconds > self.model_retry_maximum_backoff_seconds:
            raise ValueError("initial model retry backoff cannot exceed maximum backoff")
        if self.model_default_maximum_requests < self.model_retry_maximum_attempts:
            raise ValueError("default request budget must cover configured retry attempts")
        for label, url in (
            ("Ollama", self.model_ollama_base_url),
            ("OpenAI-compatible", self.model_openai_compatible_base_url),
        ):
            if url.username is not None or url.password is not None or url.query or url.fragment:
                raise ValueError(f"{label} base URL cannot contain credentials, query, or fragment")
        web_origin = urlsplit(self.web_origin)
        if (
            web_origin.scheme not in {"http", "https"}
            or not web_origin.hostname
            or web_origin.username is not None
            or web_origin.password is not None
            or web_origin.path not in {"", "/"}
            or web_origin.query
            or web_origin.fragment
            or not is_loopback_endpoint(self.web_origin)
        ):
            raise ValueError("WEB_ORIGIN must be a credential-free loopback HTTP(S) origin")
        if self.model_execution_mode == "local_only":
            for enabled, label, url in (
                (self.model_ollama_enabled, "Ollama", self.model_ollama_base_url),
                (
                    self.model_openai_compatible_enabled,
                    "OpenAI-compatible",
                    self.model_openai_compatible_base_url,
                ),
            ):
                if enabled and not is_loopback_endpoint(str(url)):
                    raise ValueError(f"{label} must use a structurally loopback base URL")
        supported = {capability.value for capability in BUILTIN_ADAPTER_CAPABILITIES}
        for label, value in (
            ("Ollama", self.model_ollama_capabilities),
            ("OpenAI-compatible", self.model_openai_compatible_capabilities),
        ):
            parts = [item.strip() for item in value.split(",") if item.strip()]
            if not parts or any(item != item.lower() for item in parts):
                raise ValueError(f"{label} capabilities must be lowercase enum values")
            if not set(parts) <= supported:
                raise ValueError(f"{label} capabilities contain an unsupported value")
        priority = [
            item.strip() for item in self.model_provider_priority.split(",") if item.strip()
        ]
        if len(priority) != len(set(priority)):
            raise ValueError("model provider priority cannot contain duplicates")
        self.parsed_model_pricing()
        grants = self.parsed_free_allowances()
        if self.model_verified_cloud_enabled and (
            self.model_execution_mode != "free_only" or not grants
        ):
            raise ValueError(
                "cloud activation requires free_only and account-specific allowance records"
            )
        return self

    @property
    def verified_cloud_execution_allowed(self) -> bool:
        return self.model_execution_mode == "free_only" and self.model_verified_cloud_enabled

    def parsed_free_allowances(self):
        from pydantic import TypeAdapter

        from app.models.ai_capacity import GROQ_ONBOARDING_ACCOUNT, FreeAllowance

        try:
            grants = TypeAdapter(list[FreeAllowance]).validate_json(self.model_free_allowances_json)
        except ValueError:
            raise ValueError("invalid nonbillable allowance configuration") from None
        if any(grant.account_id == GROQ_ONBOARDING_ACCOUNT for grant in grants):
            raise ValueError("operator onboarding confirmation is limited to qualification")
        if len(grants) > 20 or len({g.provider for g in grants}) != len(grants):
            raise ValueError("allowances require at most 20 unique provider names")
        accounts = {}
        for grant in grants:
            family = (
                "openai_subscription"
                if grant.integration in {"codex", "chatgpt"}
                else grant.integration
            )
            if family in accounts and accounts[family] != grant.account_id:
                raise ValueError("automatic account rotation within a provider is prohibited")
            accounts[family] = grant.account_id
        return grants

    def parsed_model_pricing(self) -> dict[str, dict[str, dict[str, float]]]:
        try:
            payload = json.loads(self.model_pricing_json)
        except json.JSONDecodeError as exc:
            raise ValueError("JARVIS_MODEL_PRICING_JSON must contain valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("JARVIS_MODEL_PRICING_JSON must contain an object")
        required = {"input_per_million_usd", "output_per_million_usd"}
        result: dict[str, dict[str, dict[str, float]]] = {}
        if len(payload) > 32:
            raise ValueError("pricing accepts at most 32 providers")
        for provider, models in payload.items():
            if (
                not isinstance(provider, str)
                or not provider
                or len(provider) > 120
                or not isinstance(models, dict)
            ):
                raise ValueError("pricing entries must map provider names to model objects")
            if len(models) > 256:
                raise ValueError("provider pricing accepts at most 256 models")
            result[provider] = {}
            for model, pricing in models.items():
                if (
                    not isinstance(model, str)
                    or not model
                    or len(model) > 200
                    or not isinstance(pricing, dict)
                ):
                    raise ValueError("provider pricing must map model names to rate objects")
                if set(pricing) != required:
                    raise ValueError("model pricing entries require exact input and output rates")
                if any(
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or value < 0
                    or (isinstance(value, float) and not math.isfinite(value))
                    for value in pricing.values()
                ):
                    raise ValueError("model pricing rates must be nonnegative numbers")
                result[provider][model] = {key: float(value) for key, value in pricing.items()}
        return result

    def ensure_runtime_directory(self) -> None:
        if self.database_url.startswith("sqlite") and ":memory:" not in self.database_url:
            self.data_directory.mkdir(parents=True, exist_ok=True)

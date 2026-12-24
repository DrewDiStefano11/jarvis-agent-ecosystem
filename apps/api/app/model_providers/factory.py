from __future__ import annotations

import os

from pydantic import SecretStr
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings
from app.model_providers.budget import ModelPricing, PricingTable, TaskBudget
from app.model_providers.contracts import ModelCapability
from app.model_providers.free_capacity import FreeCapacityRepository
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.ollama import OllamaProvider
from app.model_providers.openai_compatible import (
    HealthCheckStrategy,
    OpenAICompatibleProvider,
)
from app.model_providers.registry import ProviderRegistry
from app.model_providers.retry import RetryExecutor, RetryPolicy
from app.model_providers.router import ModelRouter, RoutingRequirements


def build_provider_registry(
    settings: Settings,
    sessions: sessionmaker[Session] | None = None,
    *,
    credential_resolver=None,
    configuration_guard=None,
    model_assignments=None,
    groq_capacity=None,
    quota_observer=None,
) -> ProviderRegistry:
    providers = []
    if settings.model_ollama_enabled:
        providers.append(
            OllamaProvider(
                name=settings.model_ollama_name,
                base_url=str(settings.model_ollama_base_url).rstrip("/"),
                default_model=settings.model_ollama_model,
                timeout_seconds=settings.model_ollama_timeout_seconds,
                capabilities=_capabilities(settings.model_ollama_capabilities),
                execution_mode=settings.model_execution_mode,
            )
        )
    if settings.model_openai_compatible_enabled:
        assert settings.model_openai_compatible_api_key is not None
        providers.append(
            OpenAICompatibleProvider(
                name=settings.model_openai_compatible_name,
                base_url=str(settings.model_openai_compatible_base_url).rstrip("/"),
                api_key=settings.model_openai_compatible_api_key,
                default_model=settings.model_openai_compatible_model,
                timeout_seconds=settings.model_openai_compatible_timeout_seconds,
                capabilities=_capabilities(settings.model_openai_compatible_capabilities),
                health_strategy=HealthCheckStrategy(
                    settings.model_openai_compatible_health_strategy
                ),
                execution_mode=settings.model_execution_mode,
            )
        )
    grants = [
        grant
        for grant in settings.parsed_free_allowances()
        if grant.integration != "openrouter" or settings.model_qualified_openrouter_byok_disabled
    ]
    if grants and settings.verified_cloud_execution_allowed and sessions is not None:
        capacity = FreeCapacityRepository(sessions)
        capacity.configure([grant for grant in grants if grant.window_start is not None])
        for grant in grants:
            credential = (
                credential_resolver(grant)
                if credential_resolver
                else os.environ.get(grant.credential_env)
            )
            if not credential and grant.integration != "codex":
                continue
            if grant.integration in {"chatgpt", "codex"}:
                from app.model_providers.subscription import ChatGPTPlanProvider, CodexProvider

                if grant.integration == "chatgpt":
                    from pathlib import Path

                    from app.model_providers.chatgpt_auth import load_session
                    from app.model_providers.errors import AuthenticationError

                    try:
                        session = load_session(Path(credential))
                        session.require_plan_usage(grant.session_identity or grant.account_id)
                    except (AuthenticationError, OSError):
                        continue
                    providers.append(ChatGPTPlanProvider(grant, capacity, session))
                else:
                    providers.append(CodexProvider(grant, capacity))
            else:
                providers.append(
                    OpenAICompatibleProvider(
                        name=grant.provider,
                        base_url=compatible_endpoint(grant),
                        api_key=credential
                        if isinstance(credential, SecretStr)
                        else SecretStr(credential),
                        default_model=(model_assignments or {})
                        .get(grant.provider, {})
                        .get("", sorted(grant.models)[0]),
                        execution_mode=settings.model_execution_mode,
                        health_strategy=HealthCheckStrategy.CONFIGURATION,
                        free_allowance=grant,
                        free_capacity=capacity,
                        groq_capacity=groq_capacity,
                        quota_observer=quota_observer,
                        capabilities=frozenset(
                            ModelCapability(item) for item in grant.capabilities
                        ),
                        configuration_guard=(lambda name=grant.provider: configuration_guard(name))
                        if configuration_guard
                        else None,
                    )
                )
    priority = {
        name.strip(): index
        for index, name in enumerate(settings.model_provider_priority.split(","))
        if name.strip()
    }
    providers.sort(key=lambda provider: priority.get(provider.name, len(priority)))
    return ProviderRegistry(providers)


def build_model_router(
    settings: Settings,
    sessions: sessionmaker[Session] | None = None,
    *,
    credential_resolver=None,
    configuration_guard=None,
    model_assignments=None,
    groq_capacity=None,
    quota_observer=None,
) -> ModelRouter:
    retry = RetryExecutor(
        RetryPolicy(
            maximum_attempts=settings.model_retry_maximum_attempts,
            initial_backoff_seconds=settings.model_retry_initial_backoff_seconds,
            maximum_backoff_seconds=settings.model_retry_maximum_backoff_seconds,
        )
    )
    from app.model_providers.inference_capacity import InferenceCapacity
    from app.services.host_resources import sample_host_resources

    capacity = (
        InferenceCapacity(
            sessions,
            maximum=settings.model_inference_max_concurrency,
            wait_seconds=settings.model_inference_wait_seconds,
            resources=lambda: sample_host_resources(settings.data_directory).status == "available",
        )
        if sessions is not None
        else None
    )
    return ModelRouter(
        build_provider_registry(
            settings,
            sessions,
            credential_resolver=credential_resolver,
            configuration_guard=configuration_guard,
            model_assignments=model_assignments,
            groq_capacity=groq_capacity,
            quota_observer=quota_observer,
        ),
        retry,
        model_assignments=model_assignments,
        capacity=capacity,
    )


def build_default_task_budget(settings: Settings) -> TaskBudget:
    return TaskBudget(
        maximum_requests=settings.model_default_maximum_requests,
        maximum_input_tokens=settings.model_default_maximum_input_tokens,
        maximum_output_tokens=settings.model_default_maximum_output_tokens,
        maximum_total_tokens=settings.model_default_maximum_total_tokens,
        maximum_cost_usd=settings.model_default_maximum_cost_usd,
    )


def build_default_routing_requirements(settings: Settings) -> RoutingRequirements:
    return RoutingRequirements(
        prefer_local=settings.model_prefer_local,
        allow_remote=settings.model_allow_remote,
    )


def build_model_pricing(settings: Settings) -> PricingTable:
    return {
        (provider, model): ModelPricing(**pricing)
        for provider, models in settings.parsed_model_pricing().items()
        for model, pricing in models.items()
    }


def _capabilities(value: str) -> frozenset[ModelCapability]:
    return frozenset(ModelCapability(item.strip()) for item in value.split(",") if item.strip())

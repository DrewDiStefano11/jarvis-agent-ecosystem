from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.model_providers.budget import BudgetTracker, PricingTable, TaskBudget
from app.model_providers.contracts import (
    ModelCapability,
    ModelExecutionRequest,
    ModelExecutionResponse,
    ModelProvider,
)
from app.model_providers.errors import (
    AuthenticationError,
    BudgetExceededError,
    InvalidModelRequestError,
    MalformedProviderResponseError,
    ModelProviderError,
    ProviderExecutionDisabledError,
    QuotaExhaustedError,
    UnknownProviderError,
)
from app.model_providers.ollama import OllamaProvider
from app.model_providers.registry import ProviderRegistry
from app.model_providers.retry import RetryExecutor
from app.model_providers.tool_calls import validate_tool_response

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from app.core.config import Settings


class RoutingRequirements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requested_provider: str | None = Field(default=None, min_length=1, max_length=120)
    required_capability: ModelCapability | None = None
    # A trusted caller may select an existing assignment without changing eligibility policy.
    assignment_capability: ModelCapability | None = None
    preferred_model: str | None = Field(default=None, min_length=1, max_length=200)
    prefer_local: bool = True
    allow_remote: bool = False
    allow_fallback: bool = False
    allow_quota_fallback: bool = False
    maximum_fallbacks: int = Field(default=0, ge=0, le=20)
    provider_allowlist: frozenset[str] | None = None
    provider_denylist: frozenset[str] = frozenset()

    @model_validator(mode="after")
    def validate_policy(self) -> RoutingRequirements:
        if self.provider_allowlist and self.provider_allowlist & self.provider_denylist:
            raise ValueError("provider allowlist and denylist overlap")
        if not self.allow_fallback and self.maximum_fallbacks:
            raise ValueError("maximum_fallbacks requires allow_fallback")
        if self.allow_quota_fallback and not self.allow_fallback:
            raise ValueError("quota fallback requires allow_fallback")
        return self


def planning_requirements(
    settings: Settings | None,
    *,
    requested_provider: str | None = None,
    preferred_model: str | None = None,
    assignment_capability: ModelCapability | None = None,
) -> RoutingRequirements:
    """Routing only; provider admission and native execution fences remain mandatory."""
    from app.core.config import Settings

    hosted = type(settings) is Settings and settings.verified_cloud_execution_allowed
    return RoutingRequirements(
        requested_provider=requested_provider,
        preferred_model=preferred_model,
        required_capability=ModelCapability.CHAT,
        assignment_capability=assignment_capability,
        prefer_local=not hosted or settings.model_prefer_local,
        allow_remote=hosted,
        allow_fallback=False,
    )


def planning_dispatch_allowed(settings, registry, provider_name) -> bool:
    from app.core.config import Settings

    selected = next(
        (provider for provider in registry.list() if provider.name == provider_name), None
    )
    return bool(
        type(settings) is Settings
        and settings.model_execution_mode in {"local_only", "free_only"}
        and selected is not None
        and (selected.is_local is True or settings.verified_cloud_execution_allowed)
    )


class ModelRouter:
    def __init__(
        self,
        registry: ProviderRegistry,
        retry: RetryExecutor,
        *,
        model_assignments: dict[str, dict[str, str]] | None = None,
        capacity=None,
    ) -> None:
        self.capacity = capacity
        self.registry = registry
        self.retry = retry
        self.model_assignments = {
            name: dict(assignments) for name, assignments in (model_assignments or {}).items()
        }

    def effective_model(self, provider, request, requirements):
        model, _ = self._model_selection(provider, request, requirements)
        return model

    def _model_selection(self, provider, request, requirements):
        capability = requirements.required_capability or request.required_capability
        assignments = self.model_assignments.get(provider.name, {})
        stage_assignment = requirements.assignment_capability
        assigned_model = (
            assignments.get(stage_assignment.value)
            if stage_assignment is not None and stage_assignment in provider.capabilities
            else None
        )
        for model, source in (
            (requirements.preferred_model, "preferred_model"),
            (request.model, "request_model"),
            (assigned_model, "stage_assignment"),
            (assignments.get(capability.value if capability else ""), "capability_assignment"),
            (assignments.get(""), "default_assignment"),
        ):
            if model:
                return model, source
        return provider.default_model, "provider_default"

    async def eligible(
        self,
        request: ModelExecutionRequest,
        requirements: RoutingRequirements,
    ) -> list[ModelProvider]:
        capability = requirements.required_capability or request.required_capability
        providers = self.registry.list()
        if requirements.requested_provider is not None:
            requested = self.registry.get(requirements.requested_provider)
            providers = [requested]
            if requirements.allow_fallback:
                providers.extend(
                    item for item in self.registry.list() if item.name != requested.name
                )

        # Static policy always runs before any provider health or availability operation.
        candidates = [
            provider
            for provider in providers
            if (capability is None or capability in provider.capabilities)
            and (not request.tools or ModelCapability.TOOL_CALLING in provider.capabilities)
            and (
                requirements.provider_allowlist is None
                or provider.name in requirements.provider_allowlist
            )
            and provider.name not in requirements.provider_denylist
            and (requirements.allow_remote or provider.is_local)
            and (not hasattr(provider, "supports_request") or provider.supports_request(request))
            and (
                not hasattr(provider, "free_eligible")
                or provider.free_eligible(self.effective_model(provider, request, requirements))
            )
        ]
        health = await self.registry.health(candidates)
        candidates = [item for item in candidates if health[item.name].healthy]

        available: list[ModelProvider] = []
        for provider in candidates:
            effective_model = self.effective_model(provider, request, requirements)
            observation = health[provider.name]
            if (
                type(provider) is OllamaProvider
                and provider.is_local
                and effective_model == provider.default_model
                and observation.model_available is not None
            ):
                # Ollama's health probe already read the catalog for this model.
                known = observation.model_available
            else:
                known = await provider.model_available(effective_model)
            if known is not False:
                available.append(provider)

        if requirements.requested_provider and not requirements.allow_fallback:
            if not available or available[0].name != requirements.requested_provider:
                raise UnknownProviderError(
                    "explicitly requested provider is not eligible",
                    provider=requirements.requested_provider,
                )
        if requirements.prefer_local and not requirements.requested_provider:
            available.sort(key=lambda provider: not provider.is_local)
        return available

    async def execute(
        self,
        *,
        request: ModelExecutionRequest,
        requirements: RoutingRequirements,
        budget: TaskBudget,
        pricing: PricingTable | None = None,
        before_dispatch: Callable[[str, str], Awaitable[None]] | None = None,
        after_failure: Callable[[str, str, str], Awaitable[None]] | None = None,
    ) -> ModelExecutionResponse:
        request = ModelExecutionRequest.model_validate(request.model_dump())
        tracker = BudgetTracker(budget, pricing)
        candidates = await self.eligible(request, requirements)
        if not candidates:
            if (
                any(hasattr(p, "free_eligible") for p in self.registry.list())
                and requirements.allow_remote
            ):
                raise QuotaExhaustedError(
                    "no verified free capacity; pause until allowance is verified"
                )
            raise UnknownProviderError("no healthy provider satisfies the routing requirements")
        fallback_offset = int(
            requirements.requested_provider is not None
            and candidates[0].name != requirements.requested_provider
        )
        maximum_candidates = 1 + requirements.maximum_fallbacks
        if fallback_offset >= maximum_candidates:
            raise UnknownProviderError("provider routing fallback allowance is exhausted")
        attempted: list[str] = []
        failures: list[str] = []

        for index, provider in enumerate(candidates):
            effective_model, model_source = self._model_selection(provider, request, requirements)
            # A prior candidate may have exhausted this same account bucket.
            # Skipping a profile does not dispatch or consume a fallback slot.
            if hasattr(provider, "free_eligible") and not provider.free_eligible(effective_model):
                if index == 0:
                    fallback_offset = 1
                continue
            fallback_count = len(attempted) + fallback_offset
            if fallback_count >= maximum_candidates:
                break
            attempted.append(provider.name)
            routed_request = request.model_copy(update={"model": effective_model})

            async def dispatch(provider=provider, routed_request=routed_request):
                async def before():
                    if before_dispatch is not None:
                        await before_dispatch(provider.name, routed_request.model)

                async def physical():
                    try:
                        return await provider.execute(routed_request)
                    except ModelProviderError as exc:
                        if after_failure is not None:
                            await after_failure(
                                provider.name, routed_request.model, exc.category.value
                            )
                        raise

                if self.capacity is not None:
                    return await self.capacity.run(
                        physical,
                        timeout_seconds=routed_request.timeout_seconds
                        or getattr(provider, "timeout_seconds", 30),
                        before_dispatch=before,
                    )
                await before()
                return await physical()

            try:
                response = await self.retry.execute(
                    dispatch,
                    request=routed_request,
                    budget=tracker,
                    provider_name=provider.name,
                )
                if response.provider != provider.name:
                    raise MalformedProviderResponseError(
                        "provider response identity does not match the selected provider",
                        provider=provider.name,
                        model=effective_model,
                        task_id=request.task_id,
                        correlation_id=request.correlation_id,
                    )
                validate_tool_response(response, routed_request)
                response.estimated_cost_usd = tracker.record(response)
                if not provider.is_local and hasattr(provider, "free_eligible"):
                    response.estimated_cost_usd = 0
                response.routing_metadata = {
                    "selected_provider": provider.name,
                    "selected_model": response.model,
                    "routed_model": effective_model,
                    "model_selection_source": model_source,
                    "is_local": provider.is_local,
                    "fallback_count": fallback_count,
                    "attempted_providers": attempted.copy(),
                    "failure_categories": failures.copy(),
                }
                logger.info(
                    "model request completed provider=%s model=%s latency_ms=%.3f "
                    "task_id=%s correlation_id=%s",
                    provider.name,
                    response.model,
                    response.latency_ms,
                    request.task_id,
                    request.correlation_id,
                )
                return response
            except ModelProviderError as exc:
                failures.append(exc.category.value)
                logger.info(
                    "model request failed provider=%s model=%s category=%s "
                    "task_id=%s correlation_id=%s",
                    provider.name,
                    effective_model,
                    exc.category.value,
                    request.task_id,
                    request.correlation_id,
                )
                if isinstance(
                    exc,
                    (
                        AuthenticationError,
                        InvalidModelRequestError,
                        MalformedProviderResponseError,
                        BudgetExceededError,
                        ProviderExecutionDisabledError,
                    ),
                ):
                    raise
                if isinstance(exc, QuotaExhaustedError) and not requirements.allow_quota_fallback:
                    raise
                if fallback_count + 1 >= maximum_candidates or index == len(candidates) - 1:
                    raise
        if requirements.allow_remote:
            raise QuotaExhaustedError("verified free provider routing exhausted; pause")
        raise UnknownProviderError("provider routing exhausted without a result")

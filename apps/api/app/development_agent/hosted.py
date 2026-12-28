"""Text-only development proposals under current Campaign D account authority."""

from hashlib import sha256

from pydantic import SecretStr

from app.core.config import Settings
from app.model_providers.contracts import ModelCapability
from app.model_providers.errors import ModelProviderError
from app.model_providers.free_capacity import require_allowance, require_nonbillable_account
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.openai_compatible import HealthCheckStrategy, OpenAICompatibleProvider
from app.model_providers.registry import ProviderRegistry
from app.model_providers.retry import RetryExecutor, RetryPolicy
from app.model_providers.router import ModelRouter
from app.self_build.policy import digest

REQUIRED = frozenset({ModelCapability.CODE_GENERATION, ModelCapability.STRUCTURED_OUTPUT})


def eligible(settings, provider, application_settings):
    """Recheck route authority independently of capacity for a new request."""
    if (
        not settings.enabled
        or settings.provider != "verified"
        or not isinstance(application_settings, Settings)
        or not application_settings.verified_cloud_execution_allowed
        or type(provider) is not OpenAICompatibleProvider
        or provider.is_local
        or provider.execution_mode != "free_only"
        or provider.name != settings.hosted_provider
        or provider.free_allowance is None
        or provider.free_capacity is None
        or not isinstance(provider.api_key, SecretStr)
        or not REQUIRED <= provider.capabilities
        or (provider.configuration_guard is not None and not provider.configuration_guard())
    ):
        return False
    grant = provider.free_allowance
    try:
        if (
            (
                grant.integration == "openrouter"
                and not application_settings.model_qualified_openrouter_byok_disabled
            )
            or grant not in application_settings.parsed_free_allowances()
            or provider.base_url != compatible_endpoint(grant)
            or not {item.value for item in REQUIRED} <= grant.capabilities
            or sha256(provider.api_key.get_secret_value().encode()).hexdigest()
            != grant.credential_fingerprint
            or (
                provider._client is not None and str(provider._client.base_url) != provider.base_url
            )
        ):
            return False
        if grant.integration == "groq":
            if provider.groq_capacity is None:
                return False
            require_nonbillable_account(grant, settings.model)
        else:
            require_allowance(grant, settings.model)
    except (ModelProviderError, ValueError):
        return False
    return True


def _screened_coding_provider(settings, existing, standing_routes):
    if standing_routes is None or settings.hosted_provider not in standing_routes.grants:
        return None
    return standing_routes.role_route(settings.hosted_provider, "coding")


def build_verified_router(settings, existing, application_settings, standing_routes=None):
    if not isinstance(existing, ModelRouter):
        return None
    screened = _screened_coding_provider(settings, existing, standing_routes)
    if standing_routes is not None and settings.hosted_provider in getattr(
        standing_routes, "grants", {}
    ):
        providers = [screened] if screened is not None else []
    else:
        providers = [
            item for item in existing.registry.list() if item.name == settings.hosted_provider
        ]
    if len(providers) != 1 or not eligible(settings, providers[0], application_settings):
        return None
    original = providers[0]
    selected = OpenAICompatibleProvider(
        name=original.name,
        base_url=original.base_url,
        api_key=original.api_key,
        default_model=settings.model,
        timeout_seconds=min(original.timeout_seconds, settings.timeout_seconds),
        capabilities=REQUIRED,
        health_strategy=HealthCheckStrategy.CONFIGURATION,
        execution_mode=original.execution_mode,
        client=original._client,
        free_allowance=original.free_allowance,
        free_capacity=original.free_capacity,
        configuration_guard=original.configuration_guard,
        groq_capacity=original.groq_capacity,
        groq_low_reasoning=original.groq_low_reasoning,
        quota_observer=original.quota_observer,
    )
    return ModelRouter(
        ProviderRegistry([selected]),
        RetryExecutor(RetryPolicy(maximum_attempts=1)),
        capacity=existing.capacity,
    )


def verified_router_enabled(settings, router, application_settings):
    if not isinstance(router, ModelRouter) or router.retry.policy.maximum_attempts != 1:
        return False
    providers = router.registry.list()
    return (
        len(providers) == 1
        and eligible(settings, providers[0], application_settings)
        and providers[0].default_model == settings.model
        and providers[0].capabilities == REQUIRED
    )


def route_digest(provider):
    grant = provider.free_allowance.model_dump(mode="json")
    grant["models"] = sorted(grant["models"])
    grant["capabilities"] = sorted(grant["capabilities"])
    return digest(
        {
            "provider": provider.name,
            "endpoint": provider.base_url,
            "model": provider.default_model,
            "capabilities": sorted(item.value for item in provider.capabilities),
            "allowance": grant,
        }
    )

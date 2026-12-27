from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterable

from app.model_providers.contracts import (
    HealthStatus,
    ModelCapability,
    ModelProvider,
    ProviderHealth,
    ProviderSummary,
)
from app.model_providers.errors import (
    DuplicateProviderError,
    MalformedProviderResponseError,
    UnknownProviderError,
)


class ProviderRegistry:
    def __init__(self, providers: Iterable[ModelProvider] = ()) -> None:
        self._providers: dict[str, ModelProvider] = {}
        self._lock = asyncio.Lock()
        self.qualified_routes: Callable[[], list[ModelProvider]] | None = None
        for provider in providers:
            self._register(provider)

    def _register(self, provider: ModelProvider) -> None:
        if provider.name in self._providers:
            raise DuplicateProviderError(
                f"provider {provider.name!r} is already registered", provider=provider.name
            )
        self._providers[provider.name] = provider

    async def register(self, provider: ModelProvider) -> None:
        async with self._lock:
            self._register(provider)

    async def unregister(self, name: str) -> ModelProvider:
        async with self._lock:
            provider = self._providers.pop(name, None)
            if provider is None:
                raise UnknownProviderError(f"unknown provider: {name}", provider=name)
            return provider

    def _qualified(self) -> list[ModelProvider]:
        if self.qualified_routes is None:
            return []
        return list(self.qualified_routes())

    def get(self, name: str) -> ModelProvider:
        # Screened standing routes win over any static same-name registration.
        qualified = next((item for item in self._qualified() if item.name == name), None)
        if qualified is not None:
            return qualified
        provider = self._providers.get(name)
        if provider is None:
            raise UnknownProviderError(f"unknown provider: {name}", provider=name)
        return provider

    def list(self) -> list[ModelProvider]:
        qualified = self._qualified()
        screened = {item.name for item in qualified}
        providers = [item for item in self._providers.values() if item.name not in screened]
        providers.extend(qualified)
        return providers

    def summaries(self) -> list[ProviderSummary]:
        return [provider.safe_summary() for provider in self.list()]

    def by_capability(self, capability: ModelCapability) -> list[ModelProvider]:
        return [provider for provider in self.list() if capability in provider.capabilities]

    async def health(
        self, providers: Iterable[ModelProvider] | None = None
    ) -> dict[str, ProviderHealth]:
        selected = list(providers) if providers is not None else self.list()
        results = await asyncio.gather(
            *(self._safe_health_check(provider) for provider in selected)
        )
        return {result.provider: result for result in results}

    @staticmethod
    async def _safe_health_check(provider: ModelProvider) -> ProviderHealth:
        try:
            result = await provider.health_check()
            if not isinstance(result, ProviderHealth) or result.provider != provider.name:
                raise TypeError
            return result
        except Exception:
            return ProviderHealth(
                provider=provider.name,
                healthy=False,
                status=HealthStatus.UNAVAILABLE,
                latency_ms=0,
                error_category=MalformedProviderResponseError.category.value,
                detail="provider health check violated the normalized health contract",
            )

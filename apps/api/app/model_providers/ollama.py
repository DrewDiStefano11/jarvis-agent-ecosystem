from __future__ import annotations

from time import perf_counter
from typing import Any
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from app.model_providers.base import ProviderBase
from app.model_providers.contracts import (
    BUILTIN_ADAPTER_CAPABILITIES,
    HealthStatus,
    ModelCapability,
    ModelExecutionRequest,
    ModelExecutionResponse,
    ProviderHealth,
    ProviderType,
    UsageQuality,
)
from app.model_providers.errors import (
    MalformedProviderResponseError,
    ModelProviderError,
    ProviderConfigurationError,
    ProviderExecutionDisabledError,
)
from app.model_providers.http import is_loopback_endpoint, translate_http_error
from app.model_providers.policy import (
    provider_network_health_allowed,
    require_live_provider_execution,
    require_provider_network_health,
)
from app.model_providers.tool_calls import (
    begin_native_request,
    decode_model_response,
    parse_native_calls,
    post_model_response,
    validate_tool_support,
)


class OllamaProvider(ProviderBase):
    provider_type = ProviderType.OLLAMA

    def __init__(
        self,
        *,
        name: str = "ollama",
        base_url: str = "http://127.0.0.1:11434",
        default_model: str,
        timeout_seconds: float = 30,
        capabilities: frozenset[ModelCapability] = frozenset(
            {ModelCapability.CHAT, ModelCapability.TEXT_GENERATION}
        ),
        keep_alive: str | None = None,
        execution_mode: str = "disabled",
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise ProviderConfigurationError("provider name must contain 1 to 120 characters")
        if not isinstance(default_model, str) or not default_model.strip():
            raise ProviderConfigurationError(
                "provider default model must not be empty", provider=name
            )
        if not capabilities or not capabilities <= BUILTIN_ADAPTER_CAPABILITIES:
            raise ProviderConfigurationError(
                "built-in adapter capabilities contain an unsupported value", provider=name
            )
        parsed = urlsplit(base_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ProviderConfigurationError("Ollama base URL is invalid", provider=name)
        self.name = name
        self.base_url = base_url.rstrip("/")
        self.is_local = is_loopback_endpoint(base_url)
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds
        self.capabilities = capabilities
        self.keep_alive = keep_alive
        self.execution_mode = execution_mode
        self._client = client

    def _client_or_new(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return (
            httpx.AsyncClient(
                base_url=self.base_url,
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ),
            True,
        )

    async def execute(self, request: ModelExecutionRequest) -> ModelExecutionResponse:
        begin_native_request()
        request = ModelExecutionRequest.model_validate(request.model_dump())
        validate_tool_support(request, self.capabilities, self.name)
        model = request.model or self.default_model
        if model.casefold().endswith(("-cloud", ":cloud")):
            raise ProviderExecutionDisabledError(
                "Ollama cloud models are not verified local inference"
            )
        require_live_provider_execution(
            provider=self.name,
            model=model,
            task_id=request.task_id,
            correlation_id=request.correlation_id,
            execution_mode=self.execution_mode,
            is_local=self.is_local,
        )
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {"role": message.role.value, "content": message.content}
                for message in request.messages
            ],
            "stream": False,
        }
        options: dict[str, float | int] = {}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            options["num_predict"] = request.max_output_tokens
        if options:
            payload["options"] = options
        if self.keep_alive is not None:
            payload["keep_alive"] = self.keep_alive
        if request.output_schema is not None:
            payload["format"] = request.output_schema.json_schema
        if request.prefer_no_reasoning:
            payload["think"] = False
        if request.tools:
            payload["tools"] = [tool.wire_definition() for tool in request.tools]
        client, owned = self._client_or_new()
        started = perf_counter()
        translated_error: ModelProviderError | None = None
        try:
            response = await post_model_response(
                client,
                "/api/chat",
                tools_enabled=bool(request.tools),
                provider=self.name,
                model=model,
                json=payload,
                timeout=request.timeout_seconds or self.timeout_seconds,
            )
            response.raise_for_status()
            try:
                body = decode_model_response(response, tools_enabled=bool(request.tools))
            except (ValueError, RecursionError):
                body = None
                translated_error = MalformedProviderResponseError(
                    "Ollama returned malformed JSON", provider=self.name, model=model
                )
        except ModelProviderError:
            raise
        except httpx.HTTPError as exc:
            translated_error = translate_http_error(
                exc,
                provider=self.name,
                model=model,
                task_id=request.task_id,
                correlation_id=request.correlation_id,
            )
        finally:
            if owned:
                await client.aclose()
        if translated_error is not None:
            raise translated_error
        if not isinstance(body, dict):
            raise MalformedProviderResponseError(
                "Ollama response must be an object", provider=self.name, model=model
            )
        # Legacy text envelopes may omit this marker. An explicit non-final
        # or invalid marker cannot complete a non-streaming request.
        if "done" in body and body["done"] is not True:
            raise MalformedProviderResponseError(
                "Ollama response is incomplete", provider=self.name, model=model
            )
        message = body.get("message")
        content = message.get("content") if isinstance(message, dict) else None
        calls = parse_native_calls(
            message.get("tool_calls") if isinstance(message, dict) else None,
            request=request,
            provider=self.name,
            model=body.get("model") or model,
            compatible=False,
        )
        requires_complete = calls or (
            request.output_schema and request.output_schema.name == "document_answer"
        )
        if requires_complete and (
            not isinstance(message, dict)
            or message.get("role") != "assistant"
            or body.get("done") is not True
        ):
            raise MalformedProviderResponseError(
                "Ollama structured response is incomplete", provider=self.name, model=model
            )
        if not isinstance(content, str) or (not content and not calls):
            raise MalformedProviderResponseError(
                "Ollama response is missing generated content", provider=self.name, model=model
            )
        returned_model = _optional_string(body.get("model"), self.name, model)
        finish_reason = _optional_string(body.get("done_reason"), self.name, model)
        input_tokens = _optional_integer(body.get("prompt_eval_count"), self.name, model)
        output_tokens = _optional_integer(body.get("eval_count"), self.name, model)
        try:
            return ModelExecutionResponse(
                content=content,
                tool_requests=calls,
                tool_request_id=request.tool_request_id,
                provider=self.name,
                model=returned_model or model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                usage_quality=(
                    UsageQuality.EXACT
                    if input_tokens is not None and output_tokens is not None
                    else UsageQuality.UNKNOWN
                ),
                latency_ms=(perf_counter() - started) * 1000,
                finish_reason=finish_reason,
                task_id=request.task_id,
                correlation_id=request.correlation_id,
            )
        except ValidationError:
            error = MalformedProviderResponseError(
                "Ollama response violates the normalized response contract",
                provider=self.name,
                model=model,
                task_id=request.task_id,
                correlation_id=request.correlation_id,
            )
        else:
            error = None
        if error is not None:
            raise error

    async def health_check(self) -> ProviderHealth:
        network_allowed = provider_network_health_allowed() or (
            self.execution_mode in {"local_only", "free_only"} and self.is_local
        )
        if not network_allowed:
            return ProviderHealth(
                provider=self.name,
                healthy=True,
                status=HealthStatus.CONFIGURATION_ONLY,
                latency_ms=0,
                detail="network health disabled by current project phase",
            )
        started = perf_counter()
        try:
            names = await self._list_models()
            return ProviderHealth(
                provider=self.name,
                healthy=True,
                status=HealthStatus.HEALTHY,
                latency_ms=(perf_counter() - started) * 1000,
                model_available=self.default_model in names,
                detail="provider service reachable",
            )
        except ModelProviderError as error:
            return _unhealthy(self.name, started, error)

    async def model_available(self, model: str) -> bool | None:
        network_allowed = provider_network_health_allowed() or (
            self.execution_mode in {"local_only", "free_only"} and self.is_local
        )
        if not network_allowed:
            return None
        try:
            return model in await self._list_models()
        except ModelProviderError:
            return None

    async def list_models(self) -> tuple[str, ...] | None:
        """Installed Ollama models via the existing ``/api/tags`` endpoint.

        Returns ``None`` (unknown) when the provider cannot enumerate models
        under the current execution mode. Never downloads or starts anything.
        """
        network_allowed = provider_network_health_allowed() or (
            self.execution_mode in {"local_only", "free_only"} and self.is_local
        )
        if not network_allowed:
            return None
        try:
            return tuple(sorted(await self._list_models()))
        except ModelProviderError:
            return None

    async def local_model_digest(self, model: str) -> str | None:
        """Verify an exact installed model manifest without asking Ollama to run it."""
        return (await self.local_model_digests({model})).get(model)

    async def local_model_digests(self, models: set[str]) -> dict[str, str]:
        """Read the exact requested manifests from one fresh local catalog."""
        if (
            not models
            or not self.is_local
            or self.execution_mode not in {"local_only", "free_only"}
        ):
            return {}
        try:
            body = await self._model_catalog()
        except ModelProviderError:
            return {}
        if not isinstance(body, dict) or not isinstance(body.get("models"), list):
            return {}

        entries = {}
        duplicates = set()
        for entry in body["models"]:
            if not isinstance(entry, dict):
                continue
            name = entry.get("model") or entry.get("name")
            if not isinstance(name, str) or name not in models:
                continue
            if name in entries:
                duplicates.add(name)
            entries[name] = entry

        digests = {}
        for name, entry in entries.items():
            manifest = entry.get("digest")
            if (
                name not in duplicates
                and not entry.get("remote_model")
                and not entry.get("remote_host")
                and isinstance(manifest, str)
                and len(manifest) == 64
                and all(char in "0123456789abcdef" for char in manifest)
            ):
                digests[name] = manifest
        return digests

    async def _list_models(self) -> set[str]:
        body = await self._model_catalog()
        return _model_names(body, provider=self.name, model=self.default_model)

    async def _model_catalog(self) -> object:
        network_allowed = provider_network_health_allowed() or (
            self.execution_mode in {"local_only", "free_only"} and self.is_local
        )
        require_provider_network_health(
            provider=self.name,
            model=self.default_model,
            allowed=network_allowed,
            execution_mode=self.execution_mode,
            is_local=self.is_local,
        )
        client, owned = self._client_or_new()
        body: object | None = None
        translated_error: ModelProviderError | None = None
        try:
            response = await client.get("/api/tags")
            response.raise_for_status()
            try:
                body = response.json()
            except ValueError:
                translated_error = MalformedProviderResponseError(
                    "Ollama model-list response is malformed JSON",
                    provider=self.name,
                    model=self.default_model,
                )
        except ModelProviderError:
            raise
        except httpx.HTTPError as exc:
            translated_error = translate_http_error(
                exc, provider=self.name, model=self.default_model
            )
        finally:
            if owned:
                await client.aclose()
        if translated_error is not None:
            raise translated_error
        return body


def _optional_integer(value: object, provider: str, model: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    raise MalformedProviderResponseError(
        "Ollama token usage is malformed", provider=provider, model=model
    )


def _optional_string(value: object, provider: str, model: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and value:
        return value
    raise MalformedProviderResponseError(
        "Ollama response contains an invalid optional field", provider=provider, model=model
    )


def _model_names(body: object, *, provider: str, model: str) -> set[str]:
    if not isinstance(body, dict) or not isinstance(body.get("models"), list):
        raise MalformedProviderResponseError(
            "Ollama model-list response is malformed", provider=provider, model=model
        )
    models = body["models"]
    if any(
        not isinstance(item, dict) or not isinstance(item.get("name"), str) or not item["name"]
        for item in models
    ):
        raise MalformedProviderResponseError(
            "Ollama model-list contains an invalid entry", provider=provider, model=model
        )
    return {item["name"] for item in models}


def _unhealthy(provider: str, started: float, error: ModelProviderError) -> ProviderHealth:
    return ProviderHealth(
        provider=provider,
        healthy=False,
        status=HealthStatus.UNAVAILABLE,
        latency_ms=(perf_counter() - started) * 1000,
        error_category=error.category.value,
        detail=error.message,
    )

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from hashlib import sha256
from time import perf_counter
from typing import Any
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import SecretStr, ValidationError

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
    QuotaExhaustedError,
    RateLimitError,
)
from app.model_providers.free_capacity import FreeCapacityRepository, require_allowance
from app.model_providers.groq_rate_limits import RateBlocked
from app.model_providers.http import is_loopback_endpoint, translate_http_error
from app.model_providers.policy import (
    provider_network_health_allowed,
    require_live_provider_execution,
    require_provider_network_health,
)
from app.model_providers.security import redact_secrets
from app.model_providers.tool_calls import (
    MAX_TOOL_WIRE_BYTES,
    begin_native_request,
    decode_model_response,
    parse_native_calls,
    post_model_response,
    validate_tool_support,
)
from app.models.ai_capacity import AIHubMixManualAllowance, FreeAllowance, ManualOnlyAllowance


class HealthCheckStrategy(StrEnum):
    MODELS = "models"
    ROOT = "root"
    CONFIGURATION = "configuration"


def completion_token_bound(payload, request: ModelExecutionRequest) -> int:
    """Match the Groq reservation using the serialized body and framing margins."""
    if request.max_output_tokens is None:
        raise ValueError("A bounded completion is required")
    return (
        len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
        + 64 * len(request.messages)
        + 1024
        + request.max_output_tokens
    )


class OpenAICompatibleProvider(ProviderBase):
    provider_type = ProviderType.OPENAI_COMPATIBLE

    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        api_key: SecretStr,
        default_model: str,
        timeout_seconds: float = 30,
        capabilities: frozenset[ModelCapability] = frozenset(
            {ModelCapability.CHAT, ModelCapability.TEXT_GENERATION}
        ),
        health_strategy: HealthCheckStrategy = HealthCheckStrategy.MODELS,
        custom_headers: dict[str, str] | None = None,
        execution_mode: str = "disabled",
        client: httpx.AsyncClient | None = None,
        free_allowance: FreeAllowance | None = None,
        free_capacity: FreeCapacityRepository | None = None,
        configuration_guard=None,
        groq_capacity=None,
        strict_screening: bool = False,
        groq_low_reasoning: bool = False,
        screening_json_object: bool = False,
        quota_observer=None,
    ) -> None:
        if not isinstance(name, str) or not name.strip() or len(name) > 120:
            raise ProviderConfigurationError("provider name must contain 1 to 120 characters")
        if not isinstance(default_model, str) or not default_model.strip():
            raise ProviderConfigurationError(
                "provider default model must not be empty", provider=name
            )
        if not api_key.get_secret_value():
            raise ProviderConfigurationError("an API key is required", provider=name)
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
            raise ProviderConfigurationError("provider base URL is invalid", provider=name)
        if parsed.scheme == "http" and not is_loopback_endpoint(base_url):
            raise ProviderConfigurationError(
                "remote keyed providers require an HTTPS base URL", provider=name
            )
        headers = custom_headers or {}
        secret_terms = (
            "api_key",
            "authorization",
            "token",
            "password",
            "secret",
            "credential",
        )
        if any(
            any(term in key.lower().replace("-", "_") for term in secret_terms) for key in headers
        ):
            raise ProviderConfigurationError(
                "custom headers cannot override secret-bearing headers", provider=name
            )
        if any(redact_secrets(value) != value for value in headers.values()):
            raise ProviderConfigurationError(
                "custom header values cannot contain secret patterns", provider=name
            )
        self.name = name
        self.base_url = f"{base_url.rstrip('/')}/"
        self.is_local = is_loopback_endpoint(base_url)
        self.api_key = api_key
        self.default_model = default_model
        self.timeout_seconds = timeout_seconds
        self.capabilities = capabilities
        self.health_strategy = health_strategy
        self.custom_headers = dict(headers)
        self.execution_mode = execution_mode
        self._client = client
        self.free_allowance = free_allowance
        self.free_capacity = free_capacity
        self.configuration_guard = configuration_guard
        self.groq_capacity = groq_capacity
        self.strict_screening = strict_screening
        if strict_screening and (
            free_allowance is None or execution_mode != "free_only" or configuration_guard is None
        ):
            raise ProviderConfigurationError("screening requires a guarded free allowance")
        if groq_low_reasoning and (
            configuration_guard is None
            or execution_mode != "free_only"
            or free_allowance is None
            or free_allowance.integration != "groq"
            or default_model != "openai/gpt-oss-120b"
            or free_allowance.models != {default_model}
        ):
            raise ProviderConfigurationError("Groq low reasoning requires the exact guarded model")
        self.groq_low_reasoning = groq_low_reasoning
        self.screening_json_object = screening_json_object and strict_screening
        self.quota_observer = quota_observer
        if isinstance(free_allowance, ManualOnlyAllowance) and not strict_screening:
            raise ProviderConfigurationError(
                "This provider requires isolated manual test admission"
            )
        if free_allowance is not None:
            from app.model_providers.free_endpoints import compatible_endpoint

            if free_allowance.provider != name or self.base_url != compatible_endpoint(
                free_allowance
            ):
                raise ProviderConfigurationError(
                    "allowance does not match the fixed provider endpoint"
                )

            if (
                sha256(api_key.get_secret_value().encode()).hexdigest()
                != free_allowance.credential_fingerprint
            ):
                raise ProviderConfigurationError(
                    "credential differs from the verified nonbillable account"
                )
            if client is not None and str(client.base_url) != self.base_url:
                raise ProviderConfigurationError(
                    "client endpoint differs from the verified provider"
                )

    def supports_request(self, request: ModelExecutionRequest) -> bool:
        if self.free_allowance is not None and self.free_allowance.integration == "cloudflare":
            return (
                request.max_output_tokens is not None
                and request.max_output_tokens <= 256
                and sum(len(message.content.encode("utf-8")) for message in request.messages)
                <= 4096
            )
        return True

    def free_eligible(self, model: str) -> bool:
        if self.configuration_guard is not None and not self.configuration_guard():
            return False
        if self.execution_mode in {"local_only", "free_only"} and self.is_local:
            return True
        if self.free_allowance is not None and self.free_allowance.integration == "groq":
            return bool(
                self.execution_mode == "free_only"
                and self.groq_capacity is not None
                and self.groq_capacity.available(self.free_allowance, model, 1)
            )
        return bool(
            self.execution_mode == "free_only"
            and self.free_allowance is not None
            and self.free_capacity is not None
            and self.free_capacity.available(self.free_allowance, model)
        )

    def _network_allowed(self) -> bool:
        return (
            self.execution_mode == "local_only"
            and self.is_local
            or self.free_eligible(self.default_model)
        )

    def _headers(self) -> dict[str, str]:
        return {
            **self.custom_headers,
            "Authorization": f"Bearer {self.api_key.get_secret_value()}",
        }

    def _client_or_new(self) -> tuple[httpx.AsyncClient, bool]:
        if self._client is not None:
            return self._client, False
        return (
            httpx.AsyncClient(
                base_url=self.base_url,
                headers=self._headers(),
                timeout=self.timeout_seconds,
                follow_redirects=False,
                trust_env=False,
            ),
            True,
        )

    def _require_current_configuration(self) -> None:
        if self.configuration_guard is not None and not self.configuration_guard():
            from app.model_providers.errors import ProviderExecutionDisabledError

            raise ProviderExecutionDisabledError(
                "provider configuration changed; reload current settings", provider=self.name
            )

    async def execute(
        self, request: ModelExecutionRequest, *, required_free_requests: int = 1
    ) -> ModelExecutionResponse:
        begin_native_request()
        groq = self.free_allowance is not None and self.free_allowance.integration == "groq"
        if groq and self.groq_capacity is None:
            raise ProviderExecutionDisabledError(
                "Groq requires native four-limit tracking", provider=self.name
            )
        context = {"reserved": False, "settled": False, "id": uuid4().hex} if groq else None
        try:
            return await self._execute(request, context, required_free_requests)
        except BaseException as error:
            if context is not None:
                if context["reserved"] and not context["settled"]:
                    self.groq_capacity.uncertain(
                        self.free_allowance, context["model"], context["id"]
                    )
                if isinstance(error, ModelProviderError):
                    # An uncertain physical request must never be transparently
                    # replayed, and 429 deadlines belong to the durable ledger.
                    error.retryable = False
            raise

    def completion_payload(self, request: ModelExecutionRequest) -> dict[str, Any]:
        model = request.model or self.default_model
        payload: dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    key: value
                    for key, value in {
                        "role": message.role.value,
                        "content": message.content,
                        "name": message.name,
                    }.items()
                    if value is not None
                }
                for message in request.messages
            ],
            "stream": False,
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_output_tokens is not None:
            payload["max_tokens"] = request.max_output_tokens
        if self.free_allowance is not None and self.free_allowance.integration == "groq":
            if request.max_output_tokens is None:
                raise ProviderExecutionDisabledError(
                    "Groq requires a bounded completion", provider=self.name
                )
            payload.pop("max_tokens", None)
            payload["max_completion_tokens"] = request.max_output_tokens
            if self.groq_low_reasoning:
                payload["reasoning_effort"] = "low"
        if (
            self.free_allowance is not None
            and self.configuration_guard is not None
            and self.free_allowance.integration == "cloudflare"
            and model == "@cf/openai/gpt-oss-20b"
        ):
            payload["reasoning_effort"] = "low"
        if request.tools:
            payload["tools"] = [tool.wire_definition() for tool in request.tools]
        if (
            request.output_schema is not None
            and ModelCapability.STRUCTURED_OUTPUT in self.capabilities
        ):
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {
                    "name": request.output_schema.name,
                    "schema": request.output_schema.json_schema,
                },
            }
        if self.screening_json_object and not request.tools and "response_format" not in payload:
            payload["response_format"] = {"type": "json_object"}
        if self.free_allowance is not None and self.free_allowance.integration == "openrouter":
            payload["provider"] = {
                "allow_fallbacks": False,
                "require_parameters": True,
                "max_price": {"prompt": 0, "completion": 0, "request": 0},
            }
            if request.prefer_no_reasoning and payload["model"] == "google/gemma-4-31b-it:free":
                payload["reasoning"] = {"effort": "none"}
        return payload

    async def _execute(
        self, request, groq_context, required_free_requests
    ) -> ModelExecutionResponse:
        self._require_current_configuration()
        request = ModelExecutionRequest.model_validate(request.model_dump())
        if groq_context is not None and request.max_output_tokens is None:
            request = request.model_copy(update={"max_output_tokens": 512})
        validate_tool_support(request, self.capabilities, self.name)
        model = request.model or self.default_model
        verified = False
        if self.execution_mode == "free_only" and self.free_allowance is not None:
            if self.free_allowance.integration == "groq":
                if groq_context is None or self.groq_capacity is None:
                    raise ProviderExecutionDisabledError(
                        "Groq requires native four-limit tracking", provider=self.name
                    )
                verified = True
            else:
                require_allowance(self.free_allowance, model)
                verified = self.free_capacity is not None
        require_live_provider_execution(
            provider=self.name,
            model=model,
            task_id=request.task_id,
            correlation_id=request.correlation_id,
            execution_mode=self.execution_mode,
            is_local=self.is_local,
            verified_nonbillable=verified,
        )
        if self.free_allowance is not None and self.free_allowance.integration == "cloudflare":
            from app.provider_configuration.cloudflare_onboarding import verify_workers_capacity

            if not self.supports_request(request) or not await verify_workers_capacity(
                self.free_allowance.account_id, self.api_key, required_free_requests
            ):
                raise ProviderExecutionDisabledError(
                    "Workers Free preflight or bounded request requirements failed",
                    provider=self.name,
                )
            self._require_current_configuration()
        if verified and groq_context is None:
            assert self.free_capacity is not None and self.free_allowance is not None
            self.free_capacity.reserve(
                self.free_allowance, model, required_requests=required_free_requests
            )
        payload = self.completion_payload(request)
        if groq_context is not None:
            # UTF-8 bytes bound byte-level tokenization; retain conservative
            # message framing and a fixed envelope margin in addition to output.
            groq_context["bound"] = completion_token_bound(payload, request)
            groq_context["model"] = model
        # Compatible servers have no shared switch for disabling reasoning.
        # This preference never authorizes extra requests or a larger token budget.
        client, owned = self._client_or_new()
        started = perf_counter()
        translated_error: ModelProviderError | None = None
        dispatched_at = None
        response = None
        body = None
        try:
            self._require_current_configuration()
            if groq_context is not None:
                try:
                    self.groq_capacity.reserve(
                        self.free_allowance, model, groq_context["id"], groq_context["bound"]
                    )
                except RateBlocked as blocked:
                    raise QuotaExhaustedError(
                        "Groq capacity is unavailable",
                        provider=self.name,
                        model=model,
                        metadata={
                            "dimensions": list(blocked.dimensions),
                            "retry_at": blocked.retry_at.isoformat() if blocked.retry_at else None,
                        },
                    ) from None
                groq_context["reserved"] = True
            self._require_current_configuration()
            # Enforce transport limits independently of the model's output
            # format. A plain-text Home answer still carries JSON billing,
            # model identity and token counts in the HTTP envelope.
            limit = None
            if self.strict_screening:
                limit = 65536
            elif self.free_allowance is not None:
                limit = (
                    65536
                    if not request.tools
                    and request.max_output_tokens is not None
                    and request.max_output_tokens <= 160
                    else MAX_TOOL_WIRE_BYTES
                )
            dispatched_at = datetime.now(UTC)
            response = await post_model_response(
                client,
                "chat/completions",
                tools_enabled=bool(request.tools),
                maximum_wire_bytes=limit,
                provider=self.name,
                model=model,
                json=payload,
                headers=self._headers() if self._client is not None else None,
                timeout=request.timeout_seconds or self.timeout_seconds,
            )
            if groq_context is not None:
                groq_context["received_at"] = datetime.now(UTC)
                if response.status_code == 429:
                    self.groq_capacity.rejected(
                        self.free_allowance, model, groq_context["id"], response.headers
                    )
                    groq_context["settled"] = True
            response.raise_for_status()
            try:
                body = decode_model_response(
                    response, tools_enabled=bool(request.tools), strict_json=limit is not None
                )
            except (ValueError, RecursionError):
                body = None
                translated_error = MalformedProviderResponseError(
                    "provider returned malformed JSON", provider=self.name, model=model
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
            if (
                dispatched_at is not None
                and self.quota_observer is not None
                and self.free_allowance is not None
            ):
                self.quota_observer(self.free_allowance, model, dispatched_at, response, body)
            if owned:
                await client.aclose()
        if translated_error is not None:
            if (
                (
                    isinstance(translated_error, QuotaExhaustedError)
                    or self.strict_screening
                    and isinstance(translated_error, RateLimitError)
                )
                and self.free_allowance is not None
                and groq_context is None
            ):
                assert self.free_capacity is not None
                self.free_capacity.exhaust(self.free_allowance)
            raise translated_error
        if isinstance(self.free_allowance, AIHubMixManualAllowance) and (
            response.headers.get("x-aihubmix-fallback", "").casefold() == "true"
            or response.headers.get("x-aihubmix-model", model) != model
        ):
            assert self.free_capacity is not None
            self.free_capacity.exhaust(self.free_allowance)
            raise QuotaExhaustedError(
                "AIHubMix reported a fallback outside the authorized free route",
                provider=self.name,
                model=model,
                status_code=402,
            )
        if (request.tools or self.free_allowance is not None) and (
            _contains_credential(body, self.api_key.get_secret_value())
            or _contains_credential(
                response.headers.get("x-request-id"), self.api_key.get_secret_value()
            )
        ):
            raise _malformed(self.name, model, "provider response contains a credential")
        # A free grant authorizes dispatch, never acceptance of contradictory
        # billing evidence. Do not discard an explicit charge during normalization.
        if self.free_allowance is not None and isinstance(body, dict):
            usage = body.get("usage")
            if isinstance(usage, dict) and "cost" in usage:
                cost = usage["cost"]
                if type(cost) not in (int, float) or cost != 0:
                    if groq_context is None:
                        self.free_capacity.exhaust(self.free_allowance)
                    raise QuotaExhaustedError(
                        "Provider reported inconsistent free-route cost evidence",
                        provider=self.name,
                        model=model,
                    )
        normalized = _normalize_completion(
            body,
            provider=self.name,
            requested_model=model,
            request=request,
            credential=self.api_key.get_secret_value(),
        )
        # ModelExecutionResponse derives a total from its two components.
        # Refuse contradictions before that derivation and before settlement.
        if self.free_allowance is not None and normalized["total_tokens"] is not None:
            incoming, outgoing = normalized["input_tokens"], normalized["output_tokens"]
            if (
                incoming is not None
                and outgoing is not None
                and normalized["total_tokens"] != incoming + outgoing
            ):
                raise _malformed(self.name, model, "provider reported inconsistent token usage")
        if isinstance(self.free_allowance, AIHubMixManualAllowance) and (
            "accounts that have not been recharged can only try 10 times"
            in normalized["content"].casefold()
        ):
            assert self.free_capacity is not None
            self.free_capacity.exhaust(self.free_allowance)
            raise QuotaExhaustedError(
                "AIHubMix returned a trial quota notice", provider=self.name, model=model
            )
        if self.free_allowance is not None and body.get("model") != model:
            raise _malformed(self.name, model, "provider did not confirm the exact model")
        try:
            result = ModelExecutionResponse(
                content=normalized["content"],
                tool_requests=normalized["tool_requests"],
                tool_request_id=request.tool_request_id,
                provider=self.name,
                model=normalized["model"],
                input_tokens=normalized["input_tokens"],
                output_tokens=normalized["output_tokens"],
                total_tokens=normalized["total_tokens"],
                usage_quality=normalized["usage_quality"],
                latency_ms=(perf_counter() - started) * 1000,
                finish_reason=normalized["finish_reason"],
                task_id=request.task_id,
                correlation_id=request.correlation_id,
                request_id=response.headers.get("x-request-id") or normalized["response_id"],
            )
        except ValidationError:
            error = MalformedProviderResponseError(
                "provider response violates the normalized response contract",
                provider=self.name,
                model=model,
                task_id=request.task_id,
                correlation_id=request.correlation_id,
            )
        else:
            error = None
        if error is not None:
            raise error
        if groq_context is not None:
            if (
                result.usage_quality != UsageQuality.EXACT
                # A nonempty request and result cannot cost zero tokens on
                # either side. Refuse before releasing the reservation.
                or result.input_tokens <= 0
                or result.output_tokens <= 0
                or result.output_tokens > request.max_output_tokens
                or result.total_tokens > groq_context["bound"]
            ):
                raise _malformed(self.name, model, "Groq usage does not match the reserved bounds")
            self.groq_capacity.complete(
                self.free_allowance,
                model,
                groq_context["id"],
                result.total_tokens,
                response.headers,
                received_at=groq_context["received_at"],
            )
            groq_context["settled"] = True
        return result

    async def health_check(self) -> ProviderHealth:
        network_allowed = provider_network_health_allowed() or self._network_allowed()
        if not network_allowed:
            return ProviderHealth(
                provider=self.name,
                healthy=True,
                status=HealthStatus.CONFIGURATION_ONLY,
                latency_ms=0,
                detail="network health disabled by current project phase",
            )
        if self.health_strategy == HealthCheckStrategy.CONFIGURATION:
            return ProviderHealth(
                provider=self.name,
                healthy=True,
                status=HealthStatus.CONFIGURATION_ONLY,
                latency_ms=0,
                detail="configuration validated; remote check disabled",
            )
        started = perf_counter()
        try:
            available = None
            if self.health_strategy == HealthCheckStrategy.MODELS:
                available = self.default_model in await self._list_models()
            else:
                await self._get("")
            return ProviderHealth(
                provider=self.name,
                healthy=True,
                status=HealthStatus.HEALTHY,
                latency_ms=(perf_counter() - started) * 1000,
                model_available=available,
                detail="provider service reachable",
            )
        except ModelProviderError as error:
            return ProviderHealth(
                provider=self.name,
                healthy=False,
                status=HealthStatus.UNAVAILABLE,
                latency_ms=(perf_counter() - started) * 1000,
                error_category=error.category.value,
                detail=error.message,
            )

    async def model_available(self, model: str) -> bool | None:
        if self.free_allowance is not None:
            return self.free_eligible(model)
        network_allowed = provider_network_health_allowed() or self._network_allowed()
        if not network_allowed:
            return None
        if self.health_strategy != HealthCheckStrategy.MODELS:
            return None
        try:
            return model in await self._list_models()
        except ModelProviderError:
            return None

    async def list_models(self) -> tuple[str, ...] | None:
        """Installed models advertised by this provider, or ``None`` when unknown.

        Provider adapters are never contacted for qualification; this mirrors
        :meth:`OllamaProvider.list_models` for diagnostics/discovery only.
        """
        try:
            return tuple(sorted(await self._list_models()))
        except ModelProviderError:
            return None

    async def _get(self, path: str) -> httpx.Response:
        network_allowed = provider_network_health_allowed() or self._network_allowed()
        require_provider_network_health(
            provider=self.name,
            model=self.default_model,
            allowed=network_allowed,
            execution_mode=self.execution_mode,
            is_local=self.is_local,
        )
        client, owned = self._client_or_new()
        response: httpx.Response | None = None
        translated_error: ModelProviderError | None = None
        try:
            response = await client.get(
                path, headers=self._headers() if self._client is not None else None
            )
            response.raise_for_status()
        except httpx.HTTPError as exc:
            translated_error = translate_http_error(
                exc, provider=self.name, model=self.default_model
            )
        finally:
            if owned:
                await client.aclose()
        if translated_error is not None:
            raise translated_error
        if response is None:
            raise RuntimeError("provider request completed without a response")
        return response

    async def _list_models(self) -> set[str]:
        response = await self._get("models")
        try:
            body = response.json()
        except ValueError:
            error = MalformedProviderResponseError(
                "provider models response is malformed JSON",
                provider=self.name,
                model=self.default_model,
            )
        else:
            error = None
        if error is not None:
            raise error
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise MalformedProviderResponseError(
                "provider models response is malformed",
                provider=self.name,
                model=self.default_model,
            )
        if any(
            not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"]
            for item in body["data"]
        ):
            raise MalformedProviderResponseError(
                "provider models response contains an invalid entry",
                provider=self.name,
                model=self.default_model,
            )
        return {item["id"] for item in body["data"]}


def _normalize_completion(
    body: object,
    *,
    provider: str,
    requested_model: str,
    request: ModelExecutionRequest,
    credential: str,
) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise _malformed(provider, requested_model, "response must be an object")
    choices = body.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise _malformed(provider, requested_model, "response contains no generated choice")
    message = choices[0].get("message")
    content = message.get("content") if isinstance(message, dict) else None
    returned_model = _optional_string(body.get("model"), provider, requested_model)
    calls = parse_native_calls(
        message.get("tool_calls") if isinstance(message, dict) else None,
        request=request,
        provider=provider,
        model=returned_model or requested_model,
        compatible=True,
    )
    if isinstance(message, dict) and message.get("function_call") is not None:
        raise _malformed(provider, requested_model, "legacy function calls are unsupported")
    if calls and (
        message.get("role") != "assistant" or choices[0].get("finish_reason") != "tool_calls"
    ):
        raise _malformed(provider, requested_model, "provider tool response is incomplete")
    if not calls and choices[0].get("finish_reason") == "tool_calls":
        raise _malformed(provider, requested_model, "provider tool finish reason has no calls")
    if request.tools and _contains_credential([call.model_dump() for call in calls], credential):
        raise _malformed(provider, requested_model, "provider tool response contains a credential")
    if content is None and calls:
        content = ""
    if not isinstance(content, str) or (not content and not calls):
        raise _malformed(provider, requested_model, "response is missing generated content")
    usage = body.get("usage")
    if usage is not None and not isinstance(usage, dict):
        raise _malformed(provider, requested_model, "provider usage is malformed")
    usage = usage or {}
    input_tokens = _optional_integer(usage.get("prompt_tokens"), provider, requested_model)
    output_tokens = _optional_integer(usage.get("completion_tokens"), provider, requested_model)
    total_tokens = _optional_integer(usage.get("total_tokens"), provider, requested_model)
    response_id = _optional_string(body.get("id"), provider, requested_model)
    finish_reason = _optional_string(choices[0].get("finish_reason"), provider, requested_model)
    return {
        "content": content,
        "tool_requests": calls,
        "model": returned_model or requested_model,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "usage_quality": (
            UsageQuality.EXACT
            if input_tokens is not None and output_tokens is not None
            else UsageQuality.UNKNOWN
        ),
        "finish_reason": finish_reason,
        "response_id": response_id,
    }


def _optional_integer(value: object, provider: str, model: str) -> int | None:
    if value is None:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    raise _malformed(provider, model, "provider token usage is malformed")


def _optional_string(value: object, provider: str, model: str) -> str | None:
    if value is None:
        return None
    if isinstance(value, str) and value:
        return value
    raise _malformed(provider, model, "provider response contains an invalid optional field")


def _malformed(provider: str, model: str, message: str) -> MalformedProviderResponseError:
    return MalformedProviderResponseError(message, provider=provider, model=model)


def _contains_credential(value: object, credential: str) -> bool:
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str) and credential in item:
            return True
        if isinstance(item, dict):
            pending.extend(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return False

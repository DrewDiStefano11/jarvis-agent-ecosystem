"""Operator-requested provider catalog access without inference or eligibility evidence."""

import asyncio
import json
import re
from datetime import UTC, datetime
from math import isfinite
from time import monotonic
from uuid import uuid4

import httpx

from app.core.errors import DomainError
from app.model_providers.contracts import validate_safe_identifier
from app.model_providers.free_endpoints import MANUAL_ONLY_ENDPOINTS
from app.models.ai_capacity import AIONLABS_SCREENING_MODEL, CLOUDFLARE_NATIVE_SCREENING_MODEL
from app.models.provider_configuration import (
    HostedIntegration,
    OpenRouterDailyQuotaObservation,
    ProviderIntegrationView,
    ProviderMetadataView,
)
from app.provider_configuration.cloudflare_onboarding import probe_workers_ai
from app.provider_configuration.owner_qualification import MODELS
from app.provider_configuration.quota_account import (
    openrouter_free_quota,
    read_account_quota,
)
from app.provider_configuration.quota_observations import record_observations

_METADATA_TIMEOUT_SECONDS = 8

_CATALOG_ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/models",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
    "mistral": "https://api.mistral.ai/v1/models",
    "sambanova": "https://api.sambanova.ai/v1/models",
    "cohere": "https://api.cohere.com/v1/models?endpoint=chat&page_size=256",
    "kilo": "https://ai-gateway.kilo.ai/api/v1/models",
    "opencode": "https://opencode.ai/inference/v1/models",
    "chutes": "https://llm.chutes.ai/v1/models",
    "aionlabs": "https://api.aionlabs.ai/v1/models",
    "pollinations": "https://gen.pollinations.ai/v1/models",
    "sentio_gate": "https://api.sentiogate.dev/v1/models",
    "novita": "https://api.novita.ai/openai/v1/models",
    "hyperbolic": "https://api.hyperbolic.ai/inference/v1/models",
    "siliconflow": "https://api.siliconflow.com/v1/models?sub_type=chat",
    "aihubmix": "https://aihubmix.com/api/v1/models",
    "nvidia_nim": "https://integrate.api.nvidia.com/v1/models",
    "typhoon": "https://api.opentyphoon.ai/v1/models",
}
_PUBLIC_CATALOGS = {
    "kilo",
    "opencode",
    "chutes",
    "aionlabs",
    "pollinations",
    "aihubmix",
    "nvidia_nim",
    "typhoon",
    "sambanova",
    "sentio_gate",
    "novita",
}
_AUTH_REQUIRED_CATALOGS = {"cohere", "mistral", "siliconflow", "hyperbolic"}
_KEY_CHECK_ENDPOINTS = {
    "pollinations": "https://gen.pollinations.ai/account/key/usage",
    "novita": "https://api.novita.ai/openapi/v1/billing/balance/detail",
    "kilo": "https://ai-gateway.kilo.ai/api/v1/profile",
    "opencode": "https://opencode.ai/console/api/v1/models",
}
_CATALOG_PAGINATION = {
    "cohere": ("next_page_token", "page_token"),
    "gemini": ("nextPageToken", "pageToken"),
}
_LABELS = {
    "gemini": "Google Gemini",
    "openrouter": "OpenRouter",
    "sambanova": "SambaNova",
    "nvidia_nim": "NVIDIA NIM",
    "opencode": "OpenCode",
    "novita": "Novita AI",
    "aionlabs": "AionLabs",
    "aihubmix": "AIHubMix",
    "siliconflow": "SiliconFlow",
    "sentio_gate": "SentioGate",
    "kilo": "Kilo",
}


def supported_integrations():
    return [
        ProviderIntegrationView(
            id=identifier,
            label=_LABELS.get(identifier, identifier.replace("_", " ").title()),
            metadata_check=(
                "public_catalog"
                if identifier in _PUBLIC_CATALOGS
                else "credentialed"
                if supports_metadata(identifier)
                else "unavailable"
            ),
            inference_supported=identifier in {"groq", "gemini", "openrouter", "cloudflare"},
            credential_test_supported=supports_credential_test(identifier),
            manual_test_supported=identifier in {"groq", "gemini", "openrouter"}
            or identifier in (MANUAL_ONLY_ENDPOINTS.keys() - {"aionlabs"}),
        )
        for identifier in HostedIntegration
    ]


def supports_catalog(integration):
    return integration in _CATALOG_ENDPOINTS or integration in {"cloudflare", "openrouter"}


def supports_metadata(integration):
    return supports_catalog(integration)


def supports_credential_test(integration):
    return (
        integration in _AUTH_REQUIRED_CATALOGS
        or integration in _KEY_CHECK_ENDPOINTS
        or integration in {"cloudflare", "groq", "gemini", "openrouter"}
    ) and integration != "kilo"


def _profile(service, actor, session, name, revision, expected_digest=None):
    service.authorize(actor, session)
    result = service.repository.read(session, name)
    if (
        result is None
        or result[0].revision != revision
        or (expected_digest is not None and result[0].private_digest != expected_digest)
    ):
        raise DomainError(
            "MODEL_CONFIGURATION_CHANGED",
            "Refresh the current provider profile before checking it.",
            409,
        )
    return result


async def _metadata_response(
    client,
    credential,
    endpoint,
    *,
    max_bytes=262144,
    json_content_type=False,
    array_catalog=False,
    google_key_header=False,
):
    headers = {}
    if credential:
        key = credential.get_secret_value()
        headers = (
            {"x-goog-api-key": key} if google_key_header else {"Authorization": f"Bearer {key}"}
        )
    async with client.stream(
        "GET",
        endpoint,
        headers={
            **headers,
            **({"Content-Type": "application/json"} if json_content_type else {}),
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        },
        timeout=5,
        follow_redirects=False,
    ) as response:
        if response.status_code == 403 and response.request.url.host == "api.hyperbolic.ai":
            return "provider_forbidden", None
        if response.status_code in {401, 403, 498}:
            return "authentication_failed", None
        if response.status_code == 400 and response.request.url.host == "api.cloudflare.com":
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=8192):
                if len(body) + len(chunk) > 8192:
                    break
                body.extend(chunk)
            else:
                try:
                    for error in json.loads(body).get("errors", [])[:12]:
                        if any(
                            item.get("code") == 6111
                            for item in [error, *error.get("error_chain", [])][:12]
                        ):
                            return "credential_malformed", None
                except (ValueError, TypeError, AttributeError, RecursionError):
                    pass
            return "unavailable", None
        if response.status_code == 400 and google_key_header:
            # Inspect only Google's structured error reason. Never return the error body.
            body = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=8192):
                body.extend(chunk)
                if len(body) > 8192:
                    return "unavailable", None
            try:
                error = json.loads(body)["error"]
                if any(
                    isinstance(detail, dict) and detail.get("reason") == "API_KEY_INVALID"
                    for detail in error.get("details", [])
                ):
                    return "authentication_failed", None
            except (ValueError, TypeError, KeyError, AttributeError, RecursionError):
                pass
            return "unavailable", None
        if response.status_code == 429:
            return "rate_limited", None
        if response.status_code == 404:
            return "not_found", None
        if response.status_code != 200:
            return "unavailable", None
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            return "invalid_catalog", None
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > max_bytes:
                return "invalid_catalog", None
            body.extend(chunk)
    try:
        decoded = json.loads(body)
    except (ValueError, RecursionError):
        return "invalid_catalog", None
    if array_catalog:
        return ("ok", {"data": decoded}) if isinstance(decoded, list) else ("invalid_catalog", None)
    return ("ok", decoded) if isinstance(decoded, dict) else ("invalid_catalog", None)


def _catalog_model_id(integration, model):
    # Google's catalog uses resource names while chat completions use bare model IDs.
    return model.removeprefix("models/") if integration == "gemini" else model


async def mistral_api_budget_reason(key, *, client=None):
    """Read the API refusal reason without recording account billing details."""
    owned = client is None
    if owned:
        client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5)
    try:
        state, result = await _metadata_response(
            client, key, "https://api.mistral.ai/v1/billing/spending-limits/me", max_bytes=32768
        )
        blocked = result.get("blocked") if state == "ok" else None
        api = blocked.get("api") if isinstance(blocked, dict) else None
        if isinstance(api, dict) and api.get("reason") == "no_api_budget_configured":
            return "mistral_no_api_budget"
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError):
        pass
    finally:
        if owned:
            await client.aclose()
    return "mistral_zero_cost_api_unverified"


async def _catalog(client, credential, endpoint, integration, *, recheck=None):
    max_bytes = 2_097_152 if integration == "aihubmix" else 1_048_576
    collections = {"cohere": "models", "gemini": "models"}
    fields = {"cohere": "name", "gemini": "name", "aihubmix": "model_id"}
    models = set()
    url = endpoint
    page = _CATALOG_PAGINATION.get(integration)
    seen_tokens = set()
    for _ in range(3 if page and recheck is not None else 1):
        if recheck is not None:
            recheck()
        status, payload = await _metadata_response(
            client,
            credential,
            url,
            max_bytes=max_bytes,
            json_content_type=integration == "novita",
            array_catalog=integration == "typhoon",
            google_key_header=integration == "gemini",
        )
        if status != "ok":
            return ("unavailable" if status == "not_found" else status), [], False
        records = payload.get(collections.get(integration, "data"))
        if not isinstance(records, list) or len(records) > 2048:
            return "invalid_catalog", [], False
        for record in records:
            model = record.get(fields.get(integration, "id")) if isinstance(record, dict) else None
            if not isinstance(model, str):
                return "invalid_catalog", [], False
            if credential is not None and credential.get_secret_value() in model:
                return "invalid_catalog", [], False
            if integration == "gemini":
                methods = record.get("supportedGenerationMethods", record.get("supportedActions"))
                if isinstance(methods, list) and not {
                    "generateContent",
                    "generate_content",
                }.intersection(action for action in methods if isinstance(action, str)):
                    continue
            if integration in {"kilo", "openrouter"} and model.startswith("~"):
                if re.fullmatch(r"~[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+", model):
                    continue
            if not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,200}", model):
                if integration in {"aihubmix", "cohere", "mistral", "novita"}:
                    continue
                return "invalid_catalog", [], False
            canonical = _catalog_model_id(integration, model)
            if not canonical:
                return "invalid_catalog", [], False
            validate_safe_identifier(canonical)
            models.add(canonical)
        token = payload.get(page[0]) if page is not None else None
        if not token:
            if records and not models and integration in {"kilo", "openrouter"}:
                return "invalid_catalog", [], False
            return "catalog_confirmed", sorted(models), True
        if not isinstance(token, str) or len(token) > 512 or token in seen_tokens:
            return "invalid_catalog", [], False
        if credential is not None and credential.get_secret_value() in token:
            return "invalid_catalog", [], False
        seen_tokens.add(token)
        url = httpx.URL(endpoint).copy_set_param(page[1], token)
    return "catalog_confirmed", sorted(models), False


def _openrouter_daily_quota(account, started_at, observed_at):
    quota = account.get("free_model_daily_requests")
    if not isinstance(quota, dict) or started_at.date() != observed_at.date():
        return None
    used, limit, remaining = (quota.get(field) for field in ("used", "limit", "remaining"))
    if (
        any(type(value) is not int for value in (used, limit, remaining))
        or not 0 <= used <= 1_000_000
        or not 0 < limit <= 1_000_000
        or remaining != max(0, limit - used)
    ):
        return None
    return OpenRouterDailyQuotaObservation(
        limit=limit, remaining=remaining, used=used, observed_at=observed_at
    )


async def _openrouter_metadata(client, credential, selected_model, recheck):
    deadline = asyncio.get_running_loop().time() + _METADATA_TIMEOUT_SECONDS
    started_at = datetime.now(UTC)
    async with asyncio.timeout_at(deadline):
        status, account = await _metadata_response(
            client, credential, "https://openrouter.ai/api/v1/key"
        )
    observed_at = datetime.now(UTC)
    if status != "ok":
        return {
            "state": "unavailable" if status == "not_found" else status,
            "credential_authenticated": False if status == "authentication_failed" else None,
        }
    account = account.get("data")
    if (
        not isinstance(account, dict)
        or not account.keys()
        & {"is_free_tier", "usage", "limit_remaining", "effective_budget", "budgets"}
        or ("is_free_tier" in account and type(account["is_free_tier"]) is not bool)
    ):
        return {"state": "invalid_catalog", "diagnostic": "invalid_account_response"}

    usage = account.get("usage")
    result = {"state": "unavailable", "credential_authenticated": True}
    if type(usage) in (int, float) and 0 <= usage <= 10**12 and isfinite(usage):
        result["provider_key_usage_usd"] = usage

    quota = _openrouter_daily_quota(account, started_at, observed_at)
    if quota is not None:
        result["openrouter_daily_quota"] = quota
        result["quota_observations"] = [openrouter_free_quota(quota)]

    if not selected_model:
        recheck()
        try:
            async with asyncio.timeout_at(deadline):
                state, models, _ = await _catalog(
                    client,
                    credential,
                    "https://openrouter.ai/api/v1/models?output_modalities=text&max_price=0",
                    "openrouter",
                )
        except (httpx.HTTPError, TimeoutError):
            return result
        except (ValueError, RecursionError):
            return {**result, "state": "invalid_catalog"}
        return {
            **result,
            "state": state,
            "models": [model for model in models if model.endswith(":free")][:256],
            "model_count": sum(model.endswith(":free") for model in models)
            if state == "catalog_confirmed"
            else None,
        }

    # Only canonical author/slug paths are accepted. The API may resolve an alias,
    # but an alias response cannot establish that the configured ID was returned.
    if credential.get_secret_value() in selected_model or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.:-]*", selected_model
    ):
        return result
    recheck()
    try:
        async with asyncio.timeout_at(deadline):
            status, model = await _metadata_response(
                client, credential, f"https://openrouter.ai/api/v1/model/{selected_model}"
            )
    except (httpx.HTTPError, TimeoutError):
        return result
    except (ValueError, RecursionError):
        return {**result, "state": "invalid_catalog"}
    if status == "not_found":
        return {**result, "state": "catalog_confirmed", "exact_model_available": False}
    if status != "ok":
        return {**result, "state": status}
    model = model.get("data")
    model_id = model.get("id") if isinstance(model, dict) else None
    if model_id != selected_model:
        return {**result, "state": "invalid_catalog"}
    return {
        **result,
        "state": "catalog_confirmed",
        "models": [selected_model],
        "exact_model_available": True,
    }


async def probe_catalog(
    integration,
    credential,
    selected_model,
    recheck,
    *,
    client=None,
    credential_test=False,
    cloudflare_account_id=None,
):
    is_openrouter = integration == "openrouter"
    public_catalog = integration in _PUBLIC_CATALOGS
    endpoint = _CATALOG_ENDPOINTS.get(integration)
    started = monotonic()
    recheck()
    owned = client is None
    if owned:
        client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5)
    try:
        async with asyncio.timeout(None if is_openrouter else _METADATA_TIMEOUT_SECONDS):
            recheck()
            try:
                if integration == "cloudflare":
                    metadata = await probe_workers_ai(
                        _metadata_response,
                        client,
                        credential,
                        cloudflare_account_id,
                        selected_model,
                        recheck,
                    )
                elif is_openrouter:
                    metadata = await _openrouter_metadata(
                        client, credential, selected_model, recheck
                    )
                else:
                    key_status = None
                    key_endpoint = _KEY_CHECK_ENDPOINTS.get(integration)
                    if key_endpoint and credential:
                        if integration in {"kilo", "opencode"}:
                            try:
                                async with asyncio.timeout(2):
                                    key_status, profile = await _metadata_response(
                                        client, credential, key_endpoint
                                    )
                                    if key_status == "ok":
                                        account = profile.get(
                                            "account" if integration == "kilo" else "opencode"
                                        )
                                        if not isinstance(account, dict) or (
                                            integration == "opencode"
                                            and not isinstance(account.get("models"), dict)
                                        ):
                                            key_status = "unavailable"
                            except (httpx.HTTPError, TimeoutError):
                                key_status = "unavailable"
                        else:
                            key_status, profile = await _metadata_response(
                                client,
                                credential,
                                key_endpoint,
                                max_bytes=32768,
                                json_content_type=integration == "novita",
                            )
                            if integration == "novita" and key_status == "ok":
                                balance = profile.get("availableBalance")
                                if not isinstance(balance, str) or not re.fullmatch(
                                    r"-?[0-9]{1,18}", balance
                                ):
                                    return {
                                        "state": "invalid_catalog",
                                        "diagnostic": "invalid_account_response",
                                    }
                        if key_status != "ok" and integration not in {"kilo", "opencode"}:
                            return {
                                "state": key_status if key_status != "not_found" else "unavailable",
                                "credential_authenticated": False
                                if key_status == "authentication_failed"
                                else None,
                                "latency_ms": round((monotonic() - started) * 1000),
                            }
                    state, models, complete = await _catalog(
                        client,
                        None
                        if public_catalog and not (integration == "kilo" and credential_test)
                        else credential,
                        endpoint,
                        integration,
                        recheck=recheck,
                    )
                    available = (
                        (
                            _catalog_model_id(integration, selected_model) in models
                            or (False if complete else None)
                        )
                        if selected_model and state == "catalog_confirmed"
                        else None
                    )
                    recheck()
                    observations = await read_account_quota(
                        _metadata_response, client, integration, credential, selected_model
                    )
                    recheck()
                    displayed_models = models[:256]
                    if (
                        available
                        and _catalog_model_id(integration, selected_model) not in displayed_models
                    ):
                        displayed_models = [
                            *displayed_models[:255],
                            _catalog_model_id(integration, selected_model),
                        ]
                    metadata = {
                        "quota_observations": observations,
                        **(
                            {"diagnostic": "profile_access_unverified"}
                            if integration == "kilo" and key_status != "ok"
                            else {}
                        ),
                        **(
                            {"diagnostic": "invalid_catalog_envelope"}
                            if state == "invalid_catalog"
                            else {}
                        ),
                        "state": state,
                        "model_count": len(models) if state == "catalog_confirmed" else None,
                        "catalog_complete": complete if state == "catalog_confirmed" else None,
                        "models": displayed_models,
                        "exact_model_available": available,
                        "credential_authenticated": (
                            False
                            if (not public_catalog or (integration == "kilo" and credential_test))
                            and state in {"authentication_failed", "provider_forbidden"}
                            else True
                            if key_status == "ok"
                            else None
                            if integration == "opencode"
                            else True
                            if (
                                state == "catalog_confirmed"
                                and (
                                    integration in _AUTH_REQUIRED_CATALOGS
                                    or (credential_test and supports_credential_test(integration))
                                )
                            )
                            else None
                        ),
                    }
            except httpx.HTTPError:
                metadata = {"state": "unavailable"}
            except (ValueError, RecursionError):
                metadata = {"state": "invalid_catalog"}
    except (TimeoutError, OSError):
        metadata = {"state": "unavailable"}
    finally:
        if owned:
            await client.aclose()
    return {**metadata, "latency_ms": round((monotonic() - started) * 1000)}


async def check_profile_metadata(
    service, actor, name, revision, *, client=None, catalog_only=False, fence=None
):
    check_id = uuid4().hex
    with service.app.state.task_leases._write() as session:
        if fence is not None:
            fence(session)
        row, configuration = _profile(service, actor, session, name, revision)
        integration = configuration.integration
        public_catalog = integration in _PUBLIC_CATALOGS
        if not supports_metadata(integration):
            raise DomainError(
                "MODEL_METADATA_UNSUPPORTED",
                "Model catalog checking is unavailable for this integration.",
                409,
            )
        if not public_catalog and not row.encrypted_credential:
            raise DomainError(
                "MODEL_CREDENTIAL_UNAVAILABLE", "Store a protected credential first.", 409
            )
        credential = (
            service.open_credential(row, configuration)
            if row.encrypted_credential
            and (not public_catalog or integration in _KEY_CHECK_ENDPOINTS)
            else None
        )
        cloudflare_account = configuration.cloudflare_account_id
        if not cloudflare_account and integration == "cloudflare" and configuration.allowance:
            if service.view(row, configuration).credential_evidence_matches:
                cloudflare_account = configuration.allowance.account_id
        expected_digest = row.private_digest
        selected_model = configuration.selected_model
        if catalog_only:
            grants = getattr(service.app.state.standing_routes, "qualification_grants", {})
            verified = grants.get(name)
            if verified is not None and verified.integration == integration:
                selected_model = next(iter(verified.models))
            elif integration == "cloudflare":
                selected_model = selected_model or CLOUDFLARE_NATIVE_SCREENING_MODEL
            elif integration == "aionlabs":
                selected_model = selected_model or AIONLABS_SCREENING_MODEL
            elif integration != "novita":
                selected_model = "" if integration == "openrouter" else MODELS.get(integration, "")
        service.app.state.task_leases._add_event(
            session,
            "model.provider.metadata_requested",
            "Operator requested provider model metadata",
            actor_identity_id=actor.actor_id,
            payload={"checkId": check_id, "providerName": name, "profileRevision": revision},
        )
    service.app.state.repository.refresh_event_cursor()

    def recheck():
        with service.repository.sessions() as session:
            if fence is not None:
                fence(session)
            _profile(service, actor, session, name, revision, expected_digest)

    metadata_options = (
        {"cloudflare_account_id": cloudflare_account} if integration == "cloudflare" else {}
    )
    metadata = await probe_catalog(
        integration,
        credential,
        selected_model,
        recheck,
        client=client,
        credential_test=catalog_only,
        **metadata_options,
    )
    result = ProviderMetadataView(
        provider_name=name,
        profile_revision=revision,
        **metadata,
    )
    with service.app.state.task_leases._write() as session:
        if fence is not None:
            fence(session)
        current = _profile(service, actor, session, name, revision, expected_digest)
        if result.quota_observations:
            profile = service.view(*current)
            record_observations(
                service.app,
                session,
                name,
                integration,
                profile.credential_fingerprint,
                selected_model if integration == "novita" else None,
                result.quota_observations,
                account_id=result.cloudflare_account_id,
            )
        service.app.state.task_leases._add_event(
            session,
            "model.provider.metadata_completed",
            "Provider model metadata check completed",
            actor_identity_id=actor.actor_id,
            payload={
                "checkId": check_id,
                "providerName": name,
                "profileRevision": revision,
                "status": result.state,
                "latencyMs": result.latency_ms,
                "modelCount": len(result.models),
                "diagnostic": result.diagnostic,
                **(
                    {"openRouterDailyQuota": result.openrouter_daily_quota.model_dump(mode="json")}
                    if result.openrouter_daily_quota is not None
                    else {}
                ),
            },
        )
    service.app.state.repository.refresh_event_cursor()
    return result

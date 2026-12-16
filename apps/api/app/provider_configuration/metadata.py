"""Explicit fixed-endpoint provider metadata access, never inference or eligibility evidence."""

import asyncio
import json
import re
from uuid import uuid4

import httpx

from app.core.errors import DomainError
from app.model_providers.contracts import validate_safe_identifier
from app.models.provider_configuration import ProviderMetadataView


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


async def _get(client, url, headers, maximum):
    async with client.stream(
        "GET",
        url,
        headers={**headers, "Accept": "application/json", "Accept-Encoding": "identity"},
        timeout=5,
        follow_redirects=False,
    ) as response:
        if response.status_code in {401, 403}:
            return "authentication_failed", None
        if response.status_code == 429:
            return "rate_limited", None
        if response.status_code != 200:
            return "unavailable", None
        if response.headers.get("content-encoding", "identity").lower() != "identity":
            return "invalid_catalog", None
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > maximum:
                return "invalid_catalog", None
            body.extend(chunk)
    data = json.loads(body)
    return (None, data) if isinstance(data, dict) else ("invalid_catalog", None)


async def _catalog(client, credential, configuration=None, guard=None, *, free_check=False):
    integration = configuration.integration if configuration else "groq"
    secret = credential.get_secret_value() if credential else None
    headers = {"Authorization": f"Bearer {secret}"} if secret else {}
    field, key, maximum = "data", "id", 262144
    if integration == "ollama":
        url = "http://127.0.0.1:11434/api/tags"
        field, key = "models", "name"
        headers = {}
    elif integration == "mistral":
        url = "https://api.mistral.ai/v1/models"
        maximum = 2097152
    elif integration == "cohere":
        url = "https://api.cohere.com/v1/models"
        field, key, maximum = "models", "name", 2097152
    elif integration == "groq":
        url = "https://api.groq.com/openai/v1/models"
    elif integration == "gemini":
        url = "https://generativelanguage.googleapis.com/v1beta/models?pageSize=1000"
        headers = {"x-goog-api-key": secret}
        field, key, maximum = "models", "name", 2097152
    elif integration == "cloudflare":
        account = configuration.cloudflare_account_id or (
            configuration.allowance.account_id if configuration.allowance else ""
        )
        if not re.fullmatch(r"[0-9a-fA-F]{32}", account):
            raise DomainError(
                "MODEL_ACCOUNT_REQUIRED", "Save the Cloudflare account ID first.", 409
            )
        url = f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/models/search?task=Text%20Generation"
        field, key, maximum = "result", "name", 2097152
    elif integration == "openrouter":
        # Public listings alone never authenticate a key.
        state, info = await _get(client, "https://openrouter.ai/api/v1/key", headers, 65536)
        if state:
            return state, []
        if not isinstance(info.get("data"), dict) or not info["data"]:
            return "invalid_catalog", []
        if free_check and info["data"].get("is_free_tier") is not True:
            return "invalid_catalog", []
        guard()
        url = "https://openrouter.ai/api/v1/models"
        headers, maximum = {}, 4194304
    else:
        raise DomainError("MODEL_METADATA_UNSUPPORTED", "No catalog for this provider.", 409)
    state, decoded = await _get(client, url, headers, maximum)
    if state:
        return state, []
    records = decoded.get(field)
    if (
        not isinstance(records, list)
        or len(records) > (2048 if integration == "openrouter" else 256)
        or (integration == "cloudflare" and decoded.get("success") is not True)
    ):
        return "invalid_catalog", []
    models = set()
    for record in records:
        model = record.get(key) if isinstance(record, dict) else None
        if not isinstance(model, str) or (secret and secret in model):
            return "invalid_catalog", []
        if integration == "openrouter" and not model.endswith(":free"):
            continue
        if integration == "gemini":
            if not model.startswith("models/") or "generateContent" not in record.get(
                "supportedGenerationMethods", []
            ):
                continue
            model = model.removeprefix("models/")
        if integration == "ollama" and model.casefold().endswith(("-cloud", ":cloud")):
            continue
        if not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,200}", model):
            return "invalid_catalog", []
        validate_safe_identifier(model)
        models.add(model)
    if len(models) > 256:
        return "invalid_catalog", []
    return "catalog_confirmed", sorted(models)


async def check_metadata(service, actor, name, revision, *, client=None, free_check=False):
    check_id = uuid4().hex
    with service.app.state.task_leases._write() as session:
        row, configuration = _profile(service, actor, session, name, revision)
        credential = None
        if configuration.integration != "ollama":
            if not row.encrypted_credential:
                raise DomainError(
                    "MODEL_CREDENTIAL_UNAVAILABLE", "Store a protected credential first.", 409
                )
            credential = service.decrypt(row)
        expected_digest = row.private_digest
        selected_model = configuration.selected_model
        service.app.state.task_leases._add_event(
            session,
            "model.provider.metadata_requested",
            "Operator requested provider model metadata",
            actor_identity_id=actor.actor_id,
            payload={"checkId": check_id, "providerName": name, "profileRevision": revision},
        )
    service.app.state.repository.refresh_event_cursor()
    # Recheck current authorization/configuration immediately before external access.
    with service.repository.sessions() as session:
        _profile(service, actor, session, name, revision, expected_digest)
    owned = client is None
    if owned:
        client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5)
    try:

        def guard():
            with service.repository.sessions() as session:
                _profile(service, actor, session, name, revision, expected_digest)

        async with asyncio.timeout(8):
            guard()
            try:
                state, models = await _catalog(
                    client, credential, configuration, guard, free_check=free_check
                )
            except httpx.HTTPError:
                state, models = "unavailable", []
            except (TypeError, ValueError, RecursionError):
                state, models = "invalid_catalog", []
    except (TimeoutError, OSError):
        state, models = "unavailable", []
    finally:
        if owned:
            await client.aclose()
    result = ProviderMetadataView(
        provider_name=name,
        profile_revision=revision,
        state=state,
        models=models,
        exact_model_available=selected_model in models if state == "catalog_confirmed" else None,
    )
    with service.app.state.task_leases._write() as session:
        _profile(service, actor, session, name, revision, expected_digest)
        service.app.state.task_leases._add_event(
            session,
            "model.provider.metadata_completed",
            "Provider model metadata check completed",
            actor_identity_id=actor.actor_id,
            payload={
                "checkId": check_id,
                "providerName": name,
                "profileRevision": revision,
                "status": state,
                "modelCount": len(models),
                "exactModelAvailable": result.exact_model_available,
            },
        )
    service.app.state.repository.refresh_event_cursor()
    return result


# Retain the original internal import for existing callers.
check_groq_metadata = check_metadata

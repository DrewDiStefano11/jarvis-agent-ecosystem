"""Operator-requested provider catalog access without inference or eligibility evidence."""

import asyncio
import json
import re
from math import isfinite
from uuid import uuid4

import httpx

from app.core.errors import DomainError
from app.model_providers.contracts import validate_safe_identifier
from app.models.provider_configuration import ProviderMetadataView
from app.provider_configuration.protection import unprotect

_CATALOG_ENDPOINTS = {
    "groq": "https://api.groq.com/openai/v1/models",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai/models",
}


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


async def _metadata_response(client, credential, endpoint):
    async with client.stream(
        "GET",
        endpoint,
        headers={
            "Authorization": f"Bearer {credential.get_secret_value()}",
            "Accept": "application/json",
            "Accept-Encoding": "identity",
        },
        timeout=5,
        follow_redirects=False,
    ) as response:
        if response.status_code in {401, 403}:
            return "authentication_failed", None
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
            if len(body) + len(chunk) > 262144:
                return "invalid_catalog", None
            body.extend(chunk)
    decoded = json.loads(body)
    return "ok", decoded.get("data") if isinstance(decoded, dict) else None


async def _catalog(client, credential, endpoint):
    status, records = await _metadata_response(client, credential, endpoint)
    if status != "ok":
        return ("unavailable" if status == "not_found" else status), []

    if not isinstance(records, list) or len(records) > 256:
        return "invalid_catalog", []
    models = []
    for record in records:
        model = record.get("id") if isinstance(record, dict) else None
        if (
            not isinstance(model, str)
            or not re.fullmatch(r"[A-Za-z0-9_.:/@-]{1,200}", model)
            or credential.get_secret_value() in model
        ):
            return "invalid_catalog", []
        validate_safe_identifier(model)
        models.append(model)
    return "catalog_confirmed", sorted(set(models))


async def _openrouter_metadata(client, credential, selected_model, recheck):
    status, account = await _metadata_response(
        client, credential, "https://openrouter.ai/api/v1/key"
    )
    if status != "ok":
        return {
            "state": "unavailable" if status == "not_found" else status,
            "credential_authenticated": False if status == "authentication_failed" else None,
        }
    if not isinstance(account, dict) or type(account.get("is_free_tier")) is not bool:
        return {"state": "invalid_catalog"}

    usage = account.get("usage")
    result = {"state": "unavailable", "credential_authenticated": True}
    if type(usage) in (int, float) and 0 <= usage <= 10**12 and isfinite(usage):
        result["provider_key_usage_usd"] = usage

    # Only canonical author/slug paths are accepted. The API may resolve an alias,
    # but an alias response cannot establish that the configured ID was returned.
    if credential.get_secret_value() in selected_model or not re.fullmatch(
        r"[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.:-]*", selected_model
    ):
        return result
    recheck()
    try:
        status, model = await _metadata_response(
            client, credential, f"https://openrouter.ai/api/v1/model/{selected_model}"
        )
    except httpx.HTTPError:
        return result
    except (ValueError, RecursionError):
        return {**result, "state": "invalid_catalog"}
    if status == "not_found":
        return {**result, "state": "catalog_confirmed", "exact_model_available": False}
    if status != "ok":
        return {**result, "state": status}
    model_id = model.get("id") if isinstance(model, dict) else None
    if model_id != selected_model:
        return {**result, "state": "invalid_catalog"}
    return {
        **result,
        "state": "catalog_confirmed",
        "models": [selected_model],
        "exact_model_available": True,
    }


async def check_profile_metadata(service, actor, name, revision, *, client=None):
    check_id = uuid4().hex
    with service.app.state.task_leases._write() as session:
        row, configuration = _profile(service, actor, session, name, revision)
        is_openrouter = configuration.integration == "openrouter"
        endpoint = _CATALOG_ENDPOINTS.get(configuration.integration)
        if endpoint is None and not is_openrouter:
            raise DomainError(
                "MODEL_METADATA_UNSUPPORTED",
                "Model catalog checking is unavailable for this integration.",
                409,
            )
        if not row.encrypted_credential:
            raise DomainError(
                "MODEL_CREDENTIAL_UNAVAILABLE", "Store a protected credential first.", 409
            )
        credential = unprotect(row.encrypted_credential)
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

    def recheck():
        with service.repository.sessions() as session:
            _profile(service, actor, session, name, revision, expected_digest)

    recheck()
    owned = client is None
    if owned:
        client = httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=5)
    try:
        async with asyncio.timeout(8):
            recheck()
            try:
                if is_openrouter:
                    metadata = await _openrouter_metadata(
                        client, credential, selected_model, recheck
                    )
                else:
                    state, models = await _catalog(client, credential, endpoint)
                    metadata = {
                        "state": state,
                        "models": models,
                        "exact_model_available": selected_model in models
                        if state == "catalog_confirmed"
                        else None,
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
    result = ProviderMetadataView(
        provider_name=name,
        profile_revision=revision,
        **metadata,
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
                "status": result.state,
                "modelCount": len(result.models),
            },
        )
    service.app.state.repository.refresh_event_cursor()
    return result

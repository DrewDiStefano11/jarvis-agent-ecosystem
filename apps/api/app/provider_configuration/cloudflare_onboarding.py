"""Discover Workers AI catalogs without sending inference or changing account settings."""

import re
from datetime import UTC, datetime, timedelta

import httpx

from app.provider_configuration.quota_account import read_cloudflare_quota

_BASE = "https://api.cloudflare.com/client/v4"
_ACCOUNT = re.compile(r"[a-fA-F0-9]{32}")
_NAME = re.compile(r"@(?:cf|hf)/[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+")


async def has_no_workers_subscriptions(fetch, client, account, token):
    url = f"{_BASE}/accounts/{account}/subscriptions?page=1&per_page=25"
    try:
        status, body = await fetch(client, token, url, max_bytes=16384)
    except (httpx.HTTPError, TimeoutError):
        return False
    if status != "ok" or body.get("success") is not True or body.get("result") != []:
        return False
    paging = body.get("result_info")
    return (
        isinstance(paging, dict)
        and type(paging.get("page")) is int
        and paging["page"] == 1
        and type(paging.get("count")) is int
        and paging["count"] == 0
        and type(paging.get("total_count")) is int
        and paging["total_count"] == 0
        and paging.get("next_page", False) is False
    )


async def verify_workers_capacity(account, token, required_requests):
    """Require a fresh balance and the provider-side Workers Free spending fence."""
    from app.provider_configuration.metadata import _metadata_response

    if not _ACCOUNT.fullmatch(account):
        return False
    async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=3) as client:
        observations = await read_cloudflare_quota(client, token, account)
        now = datetime.now(UTC)
        if not any(
            entry.remaining is not None
            and entry.remaining >= 500 * required_requests
            and entry.resets_at is not None
            and entry.resets_at > now + timedelta(minutes=2)
            for entry in observations
        ):
            return False
        return await has_no_workers_subscriptions(_metadata_response, client, account, token)


def _failure(state, diagnostic=None):
    return {
        "state": state,
        **({"credential_authenticated": False} if state == "authentication_failed" else {}),
        **({"diagnostic": diagnostic} if diagnostic else {}),
    }


async def probe_workers_ai(fetch, client, token, account, exact_model, recheck):
    if not token:
        return _failure("authentication_failed")
    if not account:
        recheck()
        status, payload = await fetch(
            client, token, _BASE + "/accounts?page=1&per_page=2", max_bytes=32768
        )
        if status == "rate_limited":
            return _failure(status)
        if status == "credential_malformed":
            return _failure("authentication_failed")
        if status not in {"ok", "authentication_failed"}:
            return _failure("unavailable")
        accounts = (
            payload.get("result") if status == "ok" and payload.get("success") is True else None
        )
        if not isinstance(accounts, list) or not accounts:
            return _failure("unavailable", "cloudflare_account_required")
        paging = payload.get("result_info")
        if not isinstance(paging, dict):
            return _failure("unavailable", "cloudflare_account_required")
        total, pages = paging.get("total_count"), paging.get("total_pages")
        if len(accounts) != 1 or any(type(value) is int and value > 1 for value in (total, pages)):
            return _failure("unavailable", "cloudflare_account_ambiguous")
        if not any(type(value) is int and value == 1 for value in (total, pages)) or not isinstance(
            accounts[0], dict
        ):
            return _failure("unavailable", "cloudflare_account_required")
        account = accounts[0].get("id")
    if not isinstance(account, str) or not _ACCOUNT.fullmatch(account):
        return _failure("unavailable", "cloudflare_account_required")
    account = account.lower()
    endpoint = f"{_BASE}/accounts/{account}/ai/models/search"
    models = set()
    complete = False
    for page in range(1, 4):
        recheck()
        url = httpx.URL(endpoint, params={"page": page, "per_page": 100})
        status, payload = await fetch(client, token, url, max_bytes=1_048_576)
        if status == "credential_malformed":
            return _failure("authentication_failed")
        if status in {"authentication_failed", "provider_forbidden", "not_found"}:
            return _failure("authentication_failed", "cloudflare_workers_ai_access")
        if status != "ok":
            return _failure(status)
        records = payload.get("result") if payload.get("success") is True else None
        if not isinstance(records, list) or len(records) > 100:
            return _failure("invalid_catalog", "invalid_catalog_envelope")
        for item in records:
            name = item.get("name") if isinstance(item, dict) else None
            if not isinstance(name, str) or not _NAME.fullmatch(name) or len(name) > 200:
                continue
            if token.get_secret_value() in name:
                return _failure("invalid_catalog", "invalid_catalog_envelope")
            models.add(name)
        paging = payload.get("result_info")
        pages = paging.get("total_pages") if isinstance(paging, dict) else None
        if len(records) < 100 or (type(pages) is int and page >= pages):
            complete = True
            break
    if not models:
        return _failure("invalid_catalog", "catalog_has_no_canonical_models")
    recheck()
    quotas = await read_cloudflare_quota(client, token, account)
    recheck()
    return {
        "state": "catalog_confirmed",
        "credential_authenticated": True,
        "cloudflare_account_id": account,
        "model_count": len(models),
        "models": sorted(models)[:256],
        "catalog_complete": complete,
        "exact_model_available": (True if exact_model in models else False if complete else None)
        if exact_model
        else None,
        "quota_observations": quotas,
    }

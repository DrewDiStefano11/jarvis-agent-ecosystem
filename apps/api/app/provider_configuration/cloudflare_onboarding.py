"""Discover Workers AI catalogs without sending inference or changing account settings."""

import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx

from app.models.ai_capacity import (
    CLOUDFLARE_NATIVE_SCREENING_MODEL,
    CloudflareQualificationAllowance,
)
from app.provider_configuration.quota_account import read_cloudflare_quota

_BASE = "https://api.cloudflare.com/client/v4"
_ACCOUNT = re.compile(r"[a-fA-F0-9]{32}")
_NAME = re.compile(r"@(?:cf|hf)/[A-Za-z0-9_.-]+/[A-Za-z0-9_.:-]+")


async def free_workers_allowance(fetch, client, profile, token):
    """Admit direct Workers AI only when the account has no billing subscriptions."""
    account = profile.cloudflare_account_id
    if (
        not account
        or not _ACCOUNT.fullmatch(account)
        or profile.selected_model not in {"", CLOUDFLARE_NATIVE_SCREENING_MODEL}
    ):
        return None
    if not await has_no_workers_subscriptions(fetch, client, account, token):
        return None
    observed = datetime.now(UTC)
    start = observed.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + timedelta(days=1)
    if end - observed <= timedelta(minutes=2):
        return None
    return CloudflareQualificationAllowance(
        provider=profile.provider_name,
        integration="cloudflare",
        account_id=account,
        shared_bucket="workers-ai-qualification",
        models={CLOUDFLARE_NATIVE_SCREENING_MODEL},
        credential_env="JARVIS_PROTECTED_PROVIDER_KEY",
        credential_fingerprint=sha256(token.get_secret_value().encode()).hexdigest(),
        evidence_reference="cloudflare:account-subscriptions:empty-complete",
        verified_at=observed,
        valid_until=min(observed + timedelta(minutes=5), end),
        window_start=start,
        resets_at=end,
        remaining_requests=5,
        nonbillable=True,
        automatic_recharge=False,
        credit_consumption=False,
        billing_enabled=False,
        workers_free_plan=True,
        no_gateway_credit_fallback=True,
    )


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
        and paging.get("next_page") is False
    )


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

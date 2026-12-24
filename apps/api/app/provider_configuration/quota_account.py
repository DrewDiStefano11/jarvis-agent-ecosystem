"""Read quota data from providers' fixed, read-only account endpoints."""

import asyncio
import json
import re
from datetime import UTC, datetime, timedelta

import httpx

from app.models.provider_configuration import ProviderQuotaObservation

AIHUBMIX_FREE_CONFIG = "https://aihubmix.com/call/free_quota_config"
POLLINATIONS_BALANCE = "https://gen.pollinations.ai/account/balance"


def amount(value):
    return value if type(value) in (int, float) and 0 <= value <= 10**15 else None


def count(value):
    return value if type(value) is int and 0 <= value <= 10**12 else None


def aihubmix_trial_policy(body, model, observed):
    config = body.get("data") if body.get("success") is True else None
    if not isinstance(config, dict):
        return None
    limit = count(config.get("trial_unpaid_request_limit"))
    weights = config.get("weight_map")
    weight = count(weights.get(model, 1)) if isinstance(weights, dict) else None
    if not limit or not weight or weight > 1000:
        return None
    return ProviderQuotaObservation(
        source="documented",
        unit="requests",
        window="lifetime",
        scope="account",
        limit=limit,
        observed_at=observed,
        request_weight=weight,
    )


def pollinations_quest_balance(body, observed):
    balance = body.get("accountBalance")
    tier = amount(balance.get("tier")) if isinstance(balance, dict) else None
    if tier is None:
        return None
    # 'balance' can denote the paid wallet, or a key budget. Only tier is the Quest balance.
    return ProviderQuotaObservation(
        source="provider",
        unit="credits",
        window="unspecified",
        scope="account",
        label="quest",
        remaining=tier,
        observed_at=observed,
    )


def openrouter_free_quota(daily):
    if daily is None:
        return None
    return ProviderQuotaObservation(
        source="provider",
        unit="requests",
        window="day",
        scope="account",
        limit=daily.limit,
        remaining=daily.remaining,
        used=daily.used if daily.used is not None else daily.limit - daily.remaining,
        observed_at=daily.observed_at,
    )


def novita_model_limits(body, model, observed):
    rows = body.get("data")
    if not isinstance(rows, list) or len(rows) > 100:
        return []
    limits = {}
    for row in rows:
        if (
            not isinstance(row, dict)
            or row.get("quotaObject") != model
            or row.get("productType") != "Public Endpoint"
        ):
            continue
        unit = {"RPM": "requests", "TPM": "tokens"}.get(str(row.get("quotaType")))
        limit = row.get("currentQuota")
        if unit and isinstance(limit, str) and re.fullmatch(r"[0-9]{1,12}", limit) and int(limit):
            limits.setdefault(unit, set()).add(int(limit))
    return [
        ProviderQuotaObservation(
            source="provider",
            unit=unit,
            window="minute",
            scope="model",
            label="rate_limit",
            limit=values.pop(),
            observed_at=observed,
        )
        for unit, values in limits.items()
        if len(values) == 1
    ]


async def read_account_quota(fetch, client, integration, credential, model):
    if integration == "aihubmix":
        endpoint, key = AIHUBMIX_FREE_CONFIG, None
    elif integration == "pollinations" and credential:
        endpoint, key = POLLINATIONS_BALANCE, credential
    elif integration == "novita" and credential and model:
        endpoint = httpx.URL(
            "https://api.novita.ai/openapi/v1/user/quota/list",
            params={"modal": "llm", "productType": "Public Endpoint", "quotaObject": model},
        )
        key = credential
    else:
        return []
    try:
        async with asyncio.timeout(2.5):
            status, body = await fetch(
                client, key, endpoint, max_bytes=8192, json_content_type=integration == "novita"
            )
    except (httpx.HTTPError, TimeoutError, OSError):
        return []
    if status != "ok":
        return []
    observed = datetime.now(UTC)
    if integration == "novita":
        return novita_model_limits(body, model, observed)
    observation = (
        aihubmix_trial_policy(body, model, observed)
        if integration == "aihubmix"
        else pollinations_quest_balance(body, observed)
    )
    return [observation] if observation else []


_CLOUDFLARE_QUERY = """
query Quota($account: String!, $day: Date!) {
  viewer {
    accounts(filter: {accountTag: $account}) {
      aiInferenceAdaptiveGroups(limit: 1, filter: {date: $day}) {
        sum { totalNeurons }
      }
    }
  }
}
"""


def cloudflare_daily_neurons(body, observed):
    if not isinstance(body, dict) or body.get("errors"):
        return None
    try:
        (account,) = body["data"]["viewer"]["accounts"]
        (group,) = account["aiInferenceAdaptiveGroups"]
        used = amount(group["sum"]["totalNeurons"])
    except (KeyError, TypeError, ValueError):
        return None
    if used is None:
        return None
    reset = observed.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    return ProviderQuotaObservation(
        source="provider",
        unit="neurons",
        window="day",
        scope="account",
        limit=10_000,
        used=used,
        remaining=max(0, 10_000 - used),
        observed_at=observed,
        resets_at=reset,
        valid_until=reset,
    )


async def read_cloudflare_quota(client, credential, account_id):
    if not credential or not account_id or not re.fullmatch(r"[a-fA-F0-9]{32}", account_id):
        return []
    owned = client is None
    if owned:
        client = httpx.AsyncClient(trust_env=False)
    started = datetime.now(UTC)
    try:
        async with (
            asyncio.timeout(3),
            client.stream(
                "POST",
                "https://api.cloudflare.com/client/v4/graphql",
                headers={
                    "Authorization": f"Bearer {credential.get_secret_value()}",
                    "Accept-Encoding": "identity",
                },
                json={
                    "query": _CLOUDFLARE_QUERY,
                    "variables": {"account": account_id, "day": started.date().isoformat()},
                },
                timeout=3,
                follow_redirects=False,
            ) as response,
        ):
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                return []
            wire = bytearray()
            async for chunk in response.aiter_bytes():
                if len(wire) + len(chunk) > 8192:
                    return []
                wire.extend(chunk)
        observed = datetime.now(UTC)
        if started.date() != observed.date():
            return []
        result = cloudflare_daily_neurons(json.loads(wire), observed)
        return [result] if result else []
    except (httpx.HTTPError, TimeoutError, ValueError, RecursionError, OSError):
        return []
    finally:
        if owned:
            await client.aclose()

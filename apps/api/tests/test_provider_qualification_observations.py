from datetime import UTC, datetime, timedelta

import pytest

from app.model_evaluation.screening_cases import SCREENING_CASES, normalize_json_answer
from app.provider_configuration.cloudflare_onboarding import has_no_workers_subscriptions
from app.provider_configuration.quota_observations import response_observations


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "rows", "next_page", "eligible"),
    [
        ("ok", [], False, True),
        ("ok", [], True, False),
        ("ok", [], None, False),
        ("ok", [{"status": "Paid"}], False, False),
        ("authentication_failed", [], False, False),
    ],
)
async def test_workers_free_requires_complete_authenticated_empty_subscriptions(
    status, rows, next_page, eligible
):
    async def fetch(client, token, url, *, max_bytes):
        assert url.endswith(f"/accounts/{'a' * 32}/subscriptions?page=1&per_page=25")
        return status, {
            "success": True,
            "result": rows,
            "result_info": {"page": 1, "next_page": next_page},
        }

    assert await has_no_workers_subscriptions(fetch, None, "a" * 32, None) is eligible


def test_provider_quota_counters_keep_sources_and_windows():
    now = datetime(2026, 12, 23, 18, tzinfo=UTC)
    headers = {
        "x-ratelimit-limit-requests": "30",
        "x-ratelimit-remaining-requests": "22",
        "x-ratelimit-reset-requests": "12",
        "x-ratelimit-limit-requests-day": "20",
        "x-ratelimit-remaining-requests-day": "15",
        "x-ratelimit-reset-requests-day": "3h",
    }
    minute, day = response_observations("sambanova", headers, now)
    assert (minute.source, minute.window, minute.used) == ("provider", "minute", 8)
    assert (day.window, day.remaining, day.resets_at) == ("day", 15, now + timedelta(hours=3))
    assert response_observations("cohere", headers, now)[0].window == "unspecified"
    assert not response_observations("cohere", {"x-ratelimit-limit-requests": "unknown"}, now)


def test_gateway_quota_requires_a_matching_request_policy():
    now = datetime(2026, 12, 23, 18, tzinfo=UTC)
    headers = {
        "ratelimit-policy": '"trial";q=10;w=86400',
        "ratelimit": '"unrelated";r=99;t=60, "trial";r=0;t=12',
    }
    (quota,) = response_observations("aihubmix", headers, now)
    assert (quota.window, quota.limit, quota.remaining) == ("day", 10, 0)


def test_single_json_fence_preserves_strict_format_and_semantic_validation():
    formatting, correctness = SCREENING_CASES[0].case.expectations[:2]
    valid = '{"expression":"max(lower,min(value,upper))"}'
    fenced = f"```json\n{valid}\n```"
    assert not formatting.check(fenced, None).passed
    assert formatting.check(normalize_json_answer(fenced), None).passed
    assert correctness.check(normalize_json_answer(fenced), None).passed
    assert not formatting.check(normalize_json_answer("Explanation\n" + fenced), None).passed
    duplicate = normalize_json_answer('~~~json\n{"expression":"a","expression":"b"}\n~~~')
    assert not formatting.check(duplicate, None).passed
    assert not correctness.check(normalize_json_answer('{"expression":"value"}'), None).passed


def test_gemini_quota_failure_uses_exact_free_project_metric_without_inventing_tokens():
    from app.provider_configuration.quota_observations import gemini_quota_failure

    now = datetime(2026, 12, 23, 18, tzinfo=UTC)
    model = "gemini-3.5-flash-lite"
    body = {
        "error": {
            "status": "RESOURCE_EXHAUSTED",
            "details": [
                {
                    "@type": "type.googleapis.com/google.rpc.QuotaFailure",
                    "violations": [
                        {
                            "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                            "quotaDimensions": {"model": model},
                            "quotaValue": "250",
                        },
                        {
                            "quotaId": "GenerateContentInputTokensPerModelPerMinute-FreeTier",
                            "quotaDimensions": {"model": model},
                            "quotaValue": "1000",
                        },
                        {
                            "quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier",
                            "quotaDimensions": {"model": "unrelated-model"},
                            "quotaValue": "999",
                        },
                    ],
                }
            ],
        }
    }
    requests, tokens = gemini_quota_failure(body, model, now)
    assert (
        requests.source,
        requests.scope,
        requests.window,
        requests.limit,
        requests.remaining,
    ) == (
        "provider",
        "project",
        "day",
        250,
        0,
    )
    assert (tokens.unit, tokens.limit, tokens.remaining) == ("input_tokens", 1000, None)


def test_account_quota_parsers_distinguish_balances_and_missing_usage():
    from app.provider_configuration.quota_account import (
        aihubmix_trial_policy,
        cloudflare_daily_neurons,
        pollinations_quest_balance,
    )

    now = datetime(2026, 12, 23, 18, tzinfo=UTC)
    policy = aihubmix_trial_policy(
        {"success": True, "data": {"trial_unpaid_request_limit": 9, "weight_map": {"m": 2}}},
        "m",
        now,
    )
    assert (policy.source, policy.limit, policy.remaining, policy.request_weight) == (
        "documented",
        9,
        None,
        2,
    )
    assert pollinations_quest_balance({"balance": 20}, now) is None
    quest = pollinations_quest_balance(
        {"balance": 20, "accountBalance": {"paid": 20, "tier": 0}}, now
    )
    assert (quest.label, quest.remaining) == ("quest", 0)
    assert cloudflare_daily_neurons({"data": {"viewer": {"accounts": []}}}, now) is None
    usage = cloudflare_daily_neurons(
        {
            "data": {
                "viewer": {
                    "accounts": [
                        {"aiInferenceAdaptiveGroups": [{"sum": {"totalNeurons": 121}}]},
                    ]
                }
            }
        },
        now,
    )
    assert (usage.unit, usage.used, usage.remaining, usage.resets_at) == (
        "neurons",
        121,
        9879,
        datetime(2026, 12, 24, tzinfo=UTC),
    )


@pytest.mark.parametrize("integration", ["aionlabs", "cloudflare"])
def test_new_qualification_routes_require_explicit_free_account_evidence(integration, monkeypatch):
    import json

    from app.core.config import Settings
    from app.model_providers.free_endpoints import compatible_endpoint
    from app.provider_configuration.standing import approved_grants, qualification_grants

    account = "a" * 32
    scope, model, endpoint = {
        "aionlabs": (
            {"free_account_without_top_up": True, "remaining_free_tokens": 20_000},
            "aion-labs/aion-3.5-mini",
            "https://api.aionlabs.ai/v1/",
        ),
        "cloudflare": (
            {"workers_free_plan": True, "no_gateway_credit_fallback": True},
            "@cf/meta/llama-3.1-8b-instruct",
            f"https://api.cloudflare.com/client/v4/accounts/{account}/ai/v1/",
        ),
    }[integration]
    allowance = {
        "provider": integration,
        "integration": integration,
        "account_id": account,
        "shared_bucket": "synthetic-screening",
        "models": [model],
        "credential_env": "FIXTURE_KEY",
        "credential_fingerprint": "a" * 64,
        "evidence_reference": "fixture://account",
        "verified_at": "2026-12-23T18:00:00Z",
        "valid_until": "2026-12-23T18:05:00Z",
        "window_start": "2026-12-23T00:00:00Z",
        "resets_at": "2026-12-24T00:00:00Z",
        "remaining_requests": 5,
        "nonbillable": True,
        "automatic_recharge": False,
        "credit_consumption": False,
        "billing_enabled": False,
    }

    def settings(evidence):
        monkeypatch.setenv("JARVIS_MODEL_QUALIFICATION_ALLOWANCES_JSON", json.dumps([evidence]))
        return Settings()

    if integration == "cloudflare":
        assert qualification_grants(settings(allowance)) == {}
    else:
        with pytest.raises(ValueError, match="invalid native qualification allowance"):
            qualification_grants(settings(allowance))
    verified = settings(allowance | scope)
    grant = qualification_grants(verified)[integration]
    assert compatible_endpoint(grant) == endpoint
    assert not approved_grants(verified)

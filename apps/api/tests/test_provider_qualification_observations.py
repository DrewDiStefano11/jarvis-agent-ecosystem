from datetime import UTC, datetime, timedelta

from app.model_evaluation.screening_cases import SCREENING_CASES, normalize_json_answer
from app.provider_configuration.quota_observations import response_observations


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

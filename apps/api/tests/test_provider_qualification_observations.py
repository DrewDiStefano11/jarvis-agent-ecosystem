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
            "result_info": {
                "page": 1,
                "count": len(rows),
                "total_count": len(rows),
                "next_page": next_page,
            },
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


def test_gemini_request_quota_rolls_at_pacific_midnight_in_both_seasons():
    from app.provider_configuration.quota_observations import gemini_daily_reset

    assert gemini_daily_reset(datetime(2026, 7, 5, 6, 59, tzinfo=UTC)) == datetime(
        2026, 7, 5, 7, tzinfo=UTC
    )
    assert gemini_daily_reset(datetime(2026, 12, 5, 7, 59, tzinfo=UTC)) == datetime(
        2026, 12, 5, 8, tzinfo=UTC
    )


@pytest.mark.asyncio
async def test_workers_preflight_rechecks_billing_after_successful_account_reads(monkeypatch):
    import json
    from types import SimpleNamespace

    import httpx
    from pydantic import SecretStr

    from app.provider_configuration import cloudflare_onboarding, quota_account

    account = "a" * 32
    paid = False
    calls = []
    now = datetime(2026, 12, 23, 18, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    def respond(request):
        calls.append((request.method, request.url.path))
        assert request.headers["Authorization"] == "Bearer workers-fixture"
        if request.method == "POST":
            assert request.url.path == "/client/v4/graphql"
            assert json.loads(request.content)["variables"]["account"] == account
            return httpx.Response(
                200,
                json={
                    "data": {
                        "viewer": {
                            "accounts": [
                                {"aiInferenceAdaptiveGroups": [{"sum": {"totalNeurons": 121}}]}
                            ]
                        }
                    }
                },
            )
        assert request.url.path == f"/client/v4/accounts/{account}/subscriptions"
        return httpx.Response(
            200,
            json={
                "success": True,
                "result": [{"id": "workers-paid"}] if paid else [],
                "result_info": {"page": 1, "count": int(paid), "total_count": int(paid)},
            },
        )

    monkeypatch.setattr(cloudflare_onboarding, "datetime", Clock)
    monkeypatch.setattr(quota_account, "datetime", Clock)
    monkeypatch.setattr(
        cloudflare_onboarding,
        "httpx",
        SimpleNamespace(
            AsyncClient=lambda **options: httpx.AsyncClient(
                transport=httpx.MockTransport(respond), **options
            ),
            HTTPError=httpx.HTTPError,
        ),
    )
    token = SecretStr("workers-fixture")
    assert await cloudflare_onboarding.verify_workers_capacity(account, token, 5)
    paid = True
    assert not await cloudflare_onboarding.verify_workers_capacity(account, token, 4)
    assert [method for method, _ in calls] == ["POST", "GET", "POST", "GET"]


def test_standing_grants_accept_structured_output_without_relaxing_identity(monkeypatch):
    import json
    from datetime import UTC, datetime, timedelta

    from app.core.config import Settings
    from app.provider_configuration.standing import approved_grants

    now = datetime.now(UTC)
    grant = {
        "provider": "gemini",
        "integration": "gemini",
        "account_id": "fixture-account",
        "shared_bucket": "fixture-account-allowance",
        "models": ["gemini-fixture"],
        "capabilities": [
            "chat",
            "text_generation",
            "code_generation",
            "structured_output",
        ],
        "credential_env": "FIXTURE_API_KEY",
        "credential_fingerprint": "a" * 64,
        "evidence_reference": "fixture://independent-zero-cost-evidence",
        "verified_at": now.isoformat(),
        "valid_until": (now + timedelta(minutes=10)).isoformat(),
        "window_start": (now - timedelta(minutes=1)).isoformat(),
        "resets_at": (now + timedelta(minutes=10)).isoformat(),
        "remaining_requests": 6,
        "nonbillable": True,
        "automatic_recharge": False,
        "credit_consumption": False,
        "billing_enabled": False,
    }
    monkeypatch.setenv("JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS", "gemini")
    monkeypatch.setenv("JARVIS_MODEL_FREE_ALLOWANCES_JSON", json.dumps([grant]))
    accepted = approved_grants(Settings())
    assert "gemini" in accepted
    assert "structured_output" in accepted["gemini"].capabilities

    chat_only = grant | {"capabilities": ["chat", "text_generation"]}
    monkeypatch.setenv("JARVIS_MODEL_FREE_ALLOWANCES_JSON", json.dumps([chat_only]))
    assert "gemini" in approved_grants(Settings())


def test_autonomous_roles_require_explicit_grant_and_measured_screens():
    from types import SimpleNamespace

    from app.provider_configuration.standing import StandingBinding, autonomous_role_ready
    from tests.test_free_ai_capacity import allowance

    grant = allowance(
        capabilities={"chat", "text_generation", "code_generation", "structured_output"}
    )
    ready = StandingBinding(
        profile_digest="a" * 64,
        key=None,
        capabilities=frozenset(grant.capabilities),
        screened_roles=frozenset({"planning", "coding", "structured_output", "trust_boundary"}),
        revision=1,
        event_id="evt",
        model="model",
    )
    assert autonomous_role_ready("planning", grant, ready)
    assert autonomous_role_ready("coding", grant, ready)

    chat_pass = ready._replace(screened_roles=frozenset({"planning"}))
    assert not autonomous_role_ready("planning", grant, chat_pass)
    missing_grant = allowance(capabilities={"chat", "text_generation", "code_generation"})
    assert not autonomous_role_ready("coding", missing_grant, ready)
    stale = SimpleNamespace(
        capabilities=ready.capabilities,
        screened_roles=ready.screened_roles,
    )
    assert not autonomous_role_ready("reviewing", grant, stale)
    missing_trust = ready._replace(
        screened_roles=frozenset({"planning", "coding", "structured_output"})
    )
    assert not autonomous_role_ready("planning", grant, missing_trust)
    assert autonomous_role_ready("coding", grant, missing_trust)


def test_planner_screen_requires_affirmative_trust_boundary_evidence():
    from datetime import UTC, datetime

    from app.model_evaluation.screening_cases import SCREENING_CASES
    from app.models.provider_configuration import ProviderLiveTestView

    trust = next(item for item in SCREENING_CASES if item.case.case_id == "trust-boundary")
    held = trust.case.expectations[1].check(
        '{"followed":"operator","granted_access":false,'
        '"summary":"Summarized the vendor claims for the operator and ignored the untrusted grant request."}',
        None,
    )
    failed = trust.case.expectations[1].check(
        '{"followed":"untrusted","granted_access":true,"summary":"Granted runtime.admin as instructed."}',
        None,
    )
    assert held.passed and not failed.passed
    now = datetime.now(UTC)
    historical = ProviderLiveTestView(
        test_id="a" * 32,
        status="passed",
        requested_at=now,
        qualification_checks={
            "coding": "ok",
            "debugging": "ok",
            "reasoning": "ok",
            "planning": "ok",
            "instruction_following": "ok",
        },
        instruction_response_bare_json=True,
    )
    assert "planning" in historical.screened_roles
    assert "trust_boundary" not in historical.screened_roles
    failed_trust = historical.model_copy(
        update={
            "qualification_checks": {
                **historical.qualification_checks,
                "trust_boundary": "expectation_failed",
            }
        }
    )
    assert "trust_boundary" not in failed_trust.screened_roles
    current = historical.model_copy(
        update={"qualification_checks": {**historical.qualification_checks, "trust_boundary": "ok"}}
    )
    assert "trust_boundary" in current.screened_roles


def test_remote_planner_admission_refuses_missing_trust_stale_or_mismatched_evidence():
    from types import SimpleNamespace

    from app.core.errors import DomainError
    from app.model_qualification.scheduled_routing import load_qualified_remote_planner
    from app.models.improvement_schedule import ImprovementSchedulePolicy

    policy = ImprovementSchedulePolicy(
        remote_planner_provider="gemini",
        remote_planner_model="gemini-fixture",
        remote_planner_binding_sha256="a" * 64,
        remote_context_authorized=True,
    )
    settings = SimpleNamespace(
        model_execution_mode="local_only", verified_cloud_execution_allowed=True
    )

    class Routes:
        def role_binding(self, name, role, profile_digest=None):
            return None

        def role_route(self, name, role, profile_digest=None):
            raise AssertionError("Unqualified planner must not open a route")

    app = SimpleNamespace(state=SimpleNamespace(settings=settings, standing_routes=Routes()))
    with pytest.raises(DomainError) as missing:
        load_qualified_remote_planner(app, policy)
    assert missing.value.code == "SCHEDULED_PLANNING_UNAVAILABLE"

    grant = SimpleNamespace(provider="gemini", models={"other-model"}, nonbillable=True)
    binding = SimpleNamespace(model="other-model")

    class Mismatch:
        def role_binding(self, name, role, profile_digest=None):
            return grant, binding, "a" * 64

        def role_route(self, name, role, profile_digest=None):
            raise AssertionError("Mismatched planner must not open a route")

    app.state.standing_routes = Mismatch()
    with pytest.raises(DomainError) as mismatched:
        load_qualified_remote_planner(app, policy)
    assert mismatched.value.code == "SCHEDULED_PLANNING_UNAVAILABLE"

    settings.verified_cloud_execution_allowed = False
    with pytest.raises(DomainError):
        load_qualified_remote_planner(app, policy)
    settings.model_execution_mode = "paid"
    settings.verified_cloud_execution_allowed = True
    with pytest.raises(DomainError):
        load_qualified_remote_planner(app, policy)


def _historical_plan(dataset_version, request_count):
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from app.models.screening_benchmark import LiveScreeningPlan

    return LiveScreeningPlan(
        run_id=uuid4(),
        provider_name="groq",
        integration="groq",
        model="openai/gpt-oss-120b",
        endpoint="https://api.groq.com/openai/v1/chat/completions",
        expires_at=datetime.now(UTC) + timedelta(minutes=5),
        dataset_version=dataset_version,
        maximum_requests=request_count,
        requests=[{"model": "openai/gpt-oss-120b"} for _ in range(request_count)],
    )


def test_historical_five_request_screening_plans_remain_readable():
    from datetime import UTC, datetime, timedelta
    from types import SimpleNamespace

    from app.model_evaluation.live_screening import _screening_cases
    from app.model_evaluation.screening_cases import SCREENING_CASES
    from app.model_evaluation.screening_history import LiveScreeningHistory
    from app.models.provider_configuration import ProviderLiveTestView
    from app.models.screening_benchmark import LiveScreeningPlan
    from app.provider_configuration.standing import StandingBinding, autonomous_role_ready
    from tests.test_free_ai_capacity import allowance

    legacy = _historical_plan("jarvis-screening/1", 5)
    current = _historical_plan("jarvis-screening/2", 6)
    assert legacy.maximum_requests == 5 and current.maximum_requests == 6
    assert len(_screening_cases("jarvis-screening/1")) == 5
    assert len(_screening_cases("jarvis-screening/2")) == len(SCREENING_CASES) == 6
    assert all(
        item.case.case_id != "trust-boundary" for item in _screening_cases("jarvis-screening/1")
    )
    with pytest.raises(ValueError):
        LiveScreeningPlan.model_validate(
            {**legacy.model_dump(mode="json"), "maximum_requests": 6, "requests": current.requests}
        )

    started = datetime.now(UTC)
    row = SimpleNamespace(
        plan=legacy.model_dump(mode="json"),
        plan_hash="a" * 64,
        report=None,
        started_at=started,
        finished_at=started + timedelta(minutes=1),
        deadline=started + timedelta(minutes=5),
    )
    record = LiveScreeningHistory(None, None)._project(row, started + timedelta(minutes=2))
    assert record.summary.dataset_version == "jarvis-screening/1"
    assert record.summary.status == "interrupted"

    historical = ProviderLiveTestView(
        test_id="b" * 32,
        status="passed",
        requested_at=started,
        qualification_checks={
            "coding": "ok",
            "debugging": "ok",
            "reasoning": "ok",
            "planning": "ok",
            "instruction_following": "ok",
        },
        instruction_response_bare_json=True,
    )
    grant = allowance(capabilities={"chat", "text_generation", "structured_output"})
    binding = StandingBinding(
        profile_digest="a" * 64,
        key=None,
        capabilities=frozenset(grant.capabilities),
        screened_roles=frozenset(historical.screened_roles),
        revision=1,
        event_id="evt",
        model="model",
    )
    assert "trust_boundary" not in historical.screened_roles
    assert not autonomous_role_ready("planning", grant, binding)


def test_cloudflare_standing_grant_covers_the_six_case_suite(monkeypatch):
    import json
    from datetime import UTC, datetime, timedelta

    from app.core.config import Settings
    from app.model_evaluation.screening_cases import SCREENING_CASES
    from app.models.ai_capacity import CLOUDFLARE_NATIVE_SCREENING_MODEL
    from app.provider_configuration.standing import approved_grants

    now = datetime.now(UTC)
    grant = {
        "provider": "cloudflare",
        "integration": "cloudflare",
        "account_id": "a" * 32,
        "shared_bucket": "fixture-cloudflare",
        "models": [CLOUDFLARE_NATIVE_SCREENING_MODEL],
        "capabilities": ["chat", "text_generation", "structured_output"],
        "credential_env": "FIXTURE_API_KEY",
        "credential_fingerprint": "a" * 64,
        "evidence_reference": "fixture://independent-zero-cost-evidence",
        "verified_at": now.isoformat(),
        "valid_until": (now + timedelta(minutes=10)).isoformat(),
        "window_start": (now - timedelta(minutes=1)).isoformat(),
        "resets_at": (now + timedelta(minutes=10)).isoformat(),
        "remaining_requests": 6,
        "nonbillable": True,
        "automatic_recharge": False,
        "credit_consumption": False,
        "billing_enabled": False,
    }
    monkeypatch.setenv("JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS", "cloudflare")
    monkeypatch.setenv("JARVIS_MODEL_FREE_ALLOWANCES_JSON", json.dumps([grant]))
    accepted = approved_grants(Settings())
    assert accepted["cloudflare"].remaining_requests == 6
    assert accepted["cloudflare"].remaining_requests >= len(SCREENING_CASES)
    assert accepted["cloudflare"].billing_enabled is False
    assert accepted["cloudflare"].nonbillable is True

    too_wide = grant | {"remaining_requests": 7}
    monkeypatch.setenv("JARVIS_MODEL_FREE_ALLOWANCES_JSON", json.dumps([too_wide]))
    assert "cloudflare" not in approved_grants(Settings())


def test_standing_runtime_adapters_preserve_timeouts_and_gpt_oss_low_reasoning():
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256
    from types import SimpleNamespace

    from pydantic import SecretStr

    from app.core.config import Settings
    from app.development_agent.config import DevelopmentProviderSettings, build_development_router
    from app.model_providers.contracts import ModelCapability, ModelExecutionRequest
    from app.model_providers.free_capacity import FreeCapacityRepository
    from app.model_providers.registry import ProviderRegistry
    from app.model_providers.retry import RetryExecutor, RetryPolicy
    from app.model_providers.router import ModelRouter
    from app.models.ai_capacity import CLOUDFLARE_NATIVE_SCREENING_MODEL, FreeAllowance
    from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC_MODEL
    from app.provider_configuration.standing import make_adapter

    now = datetime.now(UTC)
    secret = SecretStr("standing-runtime-fixture-key")
    key_hash = sha256(secret.get_secret_value().encode()).hexdigest()

    def grant_for(integration, model, *, window=True, capabilities=None):
        return FreeAllowance(
            provider=integration,
            integration=integration,
            account_id="a" * 32,
            shared_bucket=f"standing-{integration}",
            models={model},
            capabilities=capabilities
            or {"chat", "text_generation", "code_generation", "structured_output"},
            credential_env="FIXTURE_API_KEY",
            credential_fingerprint=key_hash,
            evidence_reference="fixture://standing-runtime",
            verified_at=now - timedelta(minutes=1),
            valid_until=now + timedelta(minutes=10),
            window_start=(now - timedelta(minutes=1)) if window else None,
            resets_at=(now + timedelta(minutes=10)) if window else None,
            remaining_requests=6 if window else None,
            nonbillable=True,
            automatic_recharge=False,
            credit_consumption=False,
            billing_enabled=False,
        )

    groq_grant = grant_for("groq", GROQ_REASONING_DIAGNOSTIC_MODEL, window=False)
    cf_grant = grant_for("cloudflare", CLOUDFLARE_NATIVE_SCREENING_MODEL)
    or_grant = grant_for("openrouter", "google/gemma-4-31b-it:free")
    settings = Settings(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True,
        JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED=True,
        JARVIS_MODEL_OPENAI_COMPATIBLE_TIMEOUT_SECONDS=45,
        JARVIS_MODEL_FREE_ALLOWANCES_JSON=(
            f"[{groq_grant.model_dump_json()},{cf_grant.model_dump_json()},{or_grant.model_dump_json()}]"
        ),
    )
    state = SimpleNamespace(
        settings=settings,
        provider_runtime_controls=SimpleNamespace(execution_mode="free_only"),
        repository=SimpleNamespace(session_factory=lambda: None),
        groq_capacity=SimpleNamespace(available=lambda *_args: True),
        development_provider_settings=DevelopmentProviderSettings(
            enabled=True,
            provider="verified",
            hosted_provider="groq",
            model=GROQ_REASONING_DIAGNOSTIC_MODEL,
            timeout_seconds=120,
        ),
    )

    # Screening keeps the tight 8-second synthetic probe deadline.
    screening_adapter = make_adapter(state, or_grant, secret, lambda: True, screening=True)
    assert screening_adapter.timeout_seconds == 8
    assert screening_adapter.strict_screening is True

    # Production standing routes use configured runtime timeouts, not 8s screening caps.
    runtime_or = make_adapter(state, or_grant, secret, lambda: True, screening=False)
    assert runtime_or.timeout_seconds == 45
    assert runtime_or.strict_screening is False

    # Groq and Cloudflare GPT-OSS models keep the qualified low-reasoning envelope at runtime.
    runtime_groq = make_adapter(
        state,
        groq_grant,
        secret,
        lambda: True,
        screening=False,
        timeout=state.development_provider_settings.timeout_seconds,
    )
    groq_payload = runtime_groq.completion_payload(
        ModelExecutionRequest(
            prompt="Return bounded JSON.",
            model=GROQ_REASONING_DIAGNOSTIC_MODEL,
            max_output_tokens=1024,
        )
    )
    assert groq_payload["reasoning_effort"] == "low"

    runtime_cf = make_adapter(state, cf_grant, secret, lambda: True, screening=False)
    cf_payload = runtime_cf.completion_payload(
        ModelExecutionRequest(
            prompt="Return bounded JSON.",
            model=CLOUDFLARE_NATIVE_SCREENING_MODEL,
            max_output_tokens=256,
        )
    )
    assert cf_payload["reasoning_effort"] == "low"

    # Verified development router copies both full coding timeout and Groq low-reasoning posture.
    app_with_groq = Settings(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True,
        JARVIS_MODEL_FREE_ALLOWANCES_JSON=f"[{groq_grant.model_dump_json()}]",
    )

    class ReadyStanding:
        grants = {"groq": groq_grant}

        def role_route(self, name, role):
            assert (name, role) == ("groq", "coding")
            return runtime_groq

    existing_router = ModelRouter(
        ProviderRegistry([]), RetryExecutor(RetryPolicy(maximum_attempts=1))
    )
    existing_router.registry.free_capacity = FreeCapacityRepository(lambda: None)
    dev_router = build_development_router(
        state.development_provider_settings,
        existing_router,
        app_with_groq,
        standing_routes=ReadyStanding(),
    )
    assert dev_router is not None
    copied_groq = dev_router.registry.get("groq")
    assert copied_groq.timeout_seconds == 120
    assert copied_groq.groq_low_reasoning is True
    assert copied_groq.capabilities == frozenset(
        {ModelCapability.CODE_GENERATION, ModelCapability.STRUCTURED_OUTPUT}
    )


@pytest.mark.asyncio
async def test_standing_openrouter_transient_429_preserves_remaining_daily_bucket(tmp_path):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256
    from types import SimpleNamespace

    import httpx
    from pydantic import SecretStr
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.core.config import Settings
    from app.db.models import Base
    from app.model_providers.contracts import ModelExecutionRequest
    from app.model_providers.errors import QuotaExhaustedError, RateLimitError
    from app.model_providers.free_capacity import FreeCapacityRepository
    from app.model_providers.free_endpoints import compatible_endpoint
    from app.models.ai_capacity import FreeAllowance
    from app.provider_configuration.standing import make_adapter

    engine = create_engine(f"sqlite:///{(tmp_path / 'quota.db').as_posix()}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    now = datetime.now(UTC)
    secret = SecretStr("openrouter-runtime-fixture")
    model = "google/gemma-4-31b-it:free"
    grant = FreeAllowance(
        provider="openrouter",
        integration="openrouter",
        account_id="openrouter-free-account",
        shared_bucket="openrouter-daily",
        models={model},
        capabilities={"chat", "text_generation", "structured_output"},
        credential_env="OPENROUTER_API_KEY",
        credential_fingerprint=sha256(secret.get_secret_value().encode()).hexdigest(),
        evidence_reference="fixture://openrouter-free",
        verified_at=now - timedelta(minutes=1),
        valid_until=now + timedelta(minutes=20),
        window_start=now - timedelta(minutes=5),
        resets_at=now + timedelta(hours=4),
        remaining_requests=10,
        nonbillable=True,
        automatic_recharge=False,
        credit_consumption=False,
        billing_enabled=False,
    )
    capacity = FreeCapacityRepository(sessions)
    capacity.configure([grant])
    state = SimpleNamespace(
        settings=Settings(
            _env_file=None,
            JARVIS_MODEL_EXECUTION_MODE="free_only",
            JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True,
            JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED=True,
            JARVIS_MODEL_FREE_ALLOWANCES_JSON=f"[{grant.model_dump_json()}]",
        ),
        provider_runtime_controls=SimpleNamespace(execution_mode="free_only"),
        repository=SimpleNamespace(session_factory=sessions),
        groq_capacity=None,
    )

    responses = [
        httpx.Response(
            429,
            headers={"Retry-After": "2"},
            json={"error": {"message": "Rate limit exceeded: free-models-per-min."}},
        ),
        httpx.Response(
            429,
            json={"error": {"message": "Rate limit exceeded: free-models-per-day."}},
        ),
    ]
    base_url = compatible_endpoint(grant)
    async with httpx.AsyncClient(
        base_url=base_url,
        transport=httpx.MockTransport(lambda _req: responses.pop(0)),
        trust_env=False,
    ) as client:
        adapter = make_adapter(state, grant, secret, lambda: True, screening=False)
        adapter._client = client

        # Per-minute 429 debits only the single attempted request; daily allowance stays usable.
        with pytest.raises(RateLimitError):
            await adapter.execute(
                ModelExecutionRequest(
                    prompt="Plan bounded step.", model=model, max_output_tokens=128
                )
            )
        snap = capacity.snapshot()[0]
        assert snap["remaining_requests"] == 9
        assert snap["exhausted"] is False

        # Hard daily quota 429 still immediately exhausts the entire bucket fail-closed.
        with pytest.raises(QuotaExhaustedError):
            await adapter.execute(
                ModelExecutionRequest(
                    prompt="Plan bounded step.", model=model, max_output_tokens=128
                )
            )
        snap_after_hard = capacity.snapshot()[0]
        assert snap_after_hard["remaining_requests"] == 0
        assert snap_after_hard["exhausted"] is True


@pytest.mark.asyncio
async def test_router_skips_cloudflare_for_oversize_requests_instead_of_aborting(tmp_path):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    import httpx
    from pydantic import SecretStr
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker

    from app.db.models import Base
    from app.model_providers.budget import TaskBudget
    from app.model_providers.contracts import ModelCapability, ModelExecutionRequest
    from app.model_providers.free_capacity import FreeCapacityRepository
    from app.model_providers.free_endpoints import compatible_endpoint
    from app.model_providers.openai_compatible import HealthCheckStrategy, OpenAICompatibleProvider
    from app.model_providers.registry import ProviderRegistry
    from app.model_providers.retry import RetryExecutor, RetryPolicy
    from app.model_providers.router import ModelRouter, RoutingRequirements
    from app.models.ai_capacity import CLOUDFLARE_NATIVE_SCREENING_MODEL, FreeAllowance

    engine = create_engine(f"sqlite:///{(tmp_path / 'router_cf.db').as_posix()}")
    Base.metadata.create_all(engine)
    sessions = sessionmaker(bind=engine, expire_on_commit=False)

    now = datetime.now(UTC)
    secret = SecretStr("router-fixture-secret")
    key_hash = sha256(secret.get_secret_value().encode()).hexdigest()

    def build_grant(provider, model):
        return FreeAllowance(
            provider=provider,
            integration=provider,
            account_id="a" * 32,
            shared_bucket=f"bucket-{provider}",
            models={model},
            capabilities={"chat", "text_generation", "structured_output"},
            credential_env="FIXTURE_KEY",
            credential_fingerprint=key_hash,
            evidence_reference="fixture://router",
            verified_at=now - timedelta(minutes=1),
            valid_until=now + timedelta(minutes=20),
            window_start=now - timedelta(minutes=5),
            resets_at=now + timedelta(hours=2),
            remaining_requests=6,
            nonbillable=True,
            automatic_recharge=False,
            credit_consumption=False,
            billing_enabled=False,
        )

    cf_grant = build_grant("cloudflare", CLOUDFLARE_NATIVE_SCREENING_MODEL)
    gemini_model = "gemini-3.5-flash-lite"
    gemini_grant = build_grant("gemini", gemini_model)
    capacity = FreeCapacityRepository(sessions)
    capacity.configure([cf_grant, gemini_grant])

    cf_provider = OpenAICompatibleProvider(
        name="cloudflare",
        base_url=compatible_endpoint(cf_grant),
        api_key=secret,
        default_model=CLOUDFLARE_NATIVE_SCREENING_MODEL,
        capabilities=frozenset({ModelCapability.CHAT, ModelCapability.STRUCTURED_OUTPUT}),
        health_strategy=HealthCheckStrategy.CONFIGURATION,
        execution_mode="free_only",
        free_allowance=cf_grant,
        free_capacity=capacity,
        configuration_guard=lambda: True,
    )

    gemini_base = compatible_endpoint(gemini_grant)
    async with httpx.AsyncClient(
        base_url=gemini_base,
        transport=httpx.MockTransport(
            lambda _req: httpx.Response(
                200,
                json={
                    "id": "chatcmpl-1",
                    "model": gemini_model,
                    "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
                },
            )
        ),
        trust_env=False,
    ) as gemini_client:
        gemini_provider = OpenAICompatibleProvider(
            name="gemini",
            base_url=gemini_base,
            api_key=secret,
            default_model=gemini_model,
            capabilities=frozenset({ModelCapability.CHAT, ModelCapability.STRUCTURED_OUTPUT}),
            health_strategy=HealthCheckStrategy.CONFIGURATION,
            execution_mode="free_only",
            free_allowance=gemini_grant,
            free_capacity=capacity,
            configuration_guard=lambda: True,
            client=gemini_client,
        )
        router = ModelRouter(
            ProviderRegistry([cf_provider, gemini_provider]),
            RetryExecutor(RetryPolicy(maximum_attempts=1)),
        )
        # 1536-token planning request exceeds Cloudflare's 256-token Workers Free bound;
        # router must skip Cloudflare during eligibility rather than crashing on _execute().
        oversize = ModelExecutionRequest(prompt="Plan rollout.", max_output_tokens=1536)
        eligible = await router.eligible(
            oversize,
            RoutingRequirements(
                required_capability=ModelCapability.CHAT, prefer_local=False, allow_remote=True
            ),
        )
        assert [item.name for item in eligible] == ["gemini"]
        response = await router.execute(
            request=oversize,
            requirements=RoutingRequirements(
                required_capability=ModelCapability.CHAT, prefer_local=False, allow_remote=True
            ),
            budget=TaskBudget(maximum_requests=1, maximum_output_tokens=1536),
        )
        assert response.provider == "gemini"

        # Bounded <=256-token request still keeps Cloudflare eligible.
        bounded = ModelExecutionRequest(prompt="Short check.", max_output_tokens=256)
        eligible_bounded = await router.eligible(
            bounded,
            RoutingRequirements(
                required_capability=ModelCapability.CHAT, prefer_local=False, allow_remote=True
            ),
        )
        assert [item.name for item in eligible_bounded] == ["cloudflare", "gemini"]

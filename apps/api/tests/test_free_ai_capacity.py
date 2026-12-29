from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.db.session import create_database_engine, create_session_factory
from app.model_providers.budget import TaskBudget
from app.model_providers.chatgpt_auth import (
    ChatGPTSession,
    PendingSignIn,
    load_session,
    save_session,
)
from app.model_providers.codex_transport import require_safe_config
from app.model_providers.contracts import ModelExecutionRequest
from app.model_providers.errors import (
    AuthenticationError,
    MalformedProviderResponseError,
    ProviderExecutionDisabledError,
    QuotaExhaustedError,
)
from app.model_providers.factory import build_provider_registry
from app.model_providers.free_capacity import FreeCapacityRepository
from app.model_providers.free_endpoints import compatible_endpoint
from app.model_providers.openai_compatible import HealthCheckStrategy, OpenAICompatibleProvider
from app.model_providers.registry import ProviderRegistry
from app.model_providers.retry import RetryExecutor, RetryPolicy
from app.model_providers.router import ModelRouter, RoutingRequirements
from app.model_providers.subscription import ChatGPTPlanProvider, CodexProvider
from app.models.ai_capacity import FreeAllowance


def allowance(provider="groq", **updates) -> FreeAllowance:
    now = datetime.now(UTC)
    return FreeAllowance.model_validate(
        {
            "provider": provider,
            "integration": "groq",
            "account_id": "verified-account",
            "shared_bucket": "account-free",
            "models": ["model"],
            "credential_env": "TEST_FREE_KEY",
            "credential_fingerprint": sha256(b"test-key").hexdigest(),
            "evidence_reference": "operator-test-evidence",
            "verified_at": now - timedelta(minutes=1),
            "valid_until": now + timedelta(hours=1),
            "window_start": now - timedelta(hours=1),
            "resets_at": now + timedelta(hours=1),
            "remaining_requests": 5,
            "nonbillable": True,
            "billing_enabled": False,
            "automatic_recharge": False,
            "credit_consumption": False,
            **updates,
        }
    )


@pytest.mark.parametrize(
    "integration", ["groq", "gemini", "openrouter", "cloudflare", "chatgpt", "codex"]
)
def test_only_native_groq_can_omit_unknown_legacy_quota_window(integration):
    from app.model_providers.free_capacity import require_allowance, require_nonbillable_account

    value = allowance(
        integration=integration,
        models={"vendor/model:free"} if integration == "openrouter" else {"model"},
    ).model_dump()
    FreeAllowance.model_validate(value)
    for field in ("window_start", "resets_at", "remaining_requests"):
        value.pop(field)
    if integration != "groq":
        with pytest.raises(ValidationError):
            FreeAllowance.model_validate(value)
        return
    account_only = FreeAllowance.model_validate(value)
    assert account_only.window_start is None and account_only.resets_at is None
    assert account_only.remaining_requests is None
    require_nonbillable_account(account_only, "model")
    with pytest.raises(ProviderExecutionDisabledError):
        require_allowance(account_only, "model")


def test_groq_cannot_supply_partial_or_invented_legacy_quota_fields():
    value = allowance().model_dump()
    value.pop("window_start")
    with pytest.raises(ValidationError):
        FreeAllowance.model_validate(value)


def test_legacy_quota_storage_cannot_turn_account_only_evidence_into_capacity(capacity):
    account_only = FreeAllowance.model_validate(
        allowance().model_dump(exclude={"window_start", "resets_at", "remaining_requests"})
    )
    with pytest.raises(ProviderExecutionDisabledError):
        capacity.configure([account_only])
    assert not capacity.available(account_only, "model")


@pytest.fixture
def capacity(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'capacity.db').as_posix()}"
    monkeypatch.setenv("JARVIS_DATABASE_URL", url)
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    engine = create_database_engine(url)
    repository = FreeCapacityRepository(create_session_factory(engine))
    yield repository
    engine.dispose()


class LegacyQuotaProbe:
    """Test double for provider-independent legacy quota/adapter assertions.

    This is not an acceptance proof. Native Groq acceptance, headers, four limits,
    concurrency and dispatch fences use the real temporary DB in test_groq_acceptance.
    """

    def __init__(self, repository):
        self.repository = repository

    def available(self, grant, model, token_bound):
        return self.repository.available(grant, model)

    def reserve(self, grant, model, request_id, token_bound):
        self.repository.reserve(grant, model)
        return request_id

    def complete(self, *args, **kwargs):
        pass

    def rejected(self, grant, *args):
        self.repository.exhaust(grant)

    def uncertain(self, grant, *args):
        pass


def provider(grant, capacity, handler):
    return OpenAICompatibleProvider(
        name=grant.provider,
        base_url=compatible_endpoint(grant),
        api_key=SecretStr("test-key"),
        default_model=sorted(grant.models)[0],
        execution_mode="free_only",
        health_strategy=HealthCheckStrategy.CONFIGURATION,
        free_allowance=grant,
        free_capacity=capacity,
        groq_capacity=LegacyQuotaProbe(capacity) if grant.integration == "groq" else None,
        client=httpx.AsyncClient(
            base_url=compatible_endpoint(grant), transport=httpx.MockTransport(handler)
        ),
    )


async def test_groq_cannot_dispatch_with_only_a_legacy_request_allowance(capacity):
    grant = allowance()
    capacity.configure([grant])
    calls = []

    def forbidden(request):
        calls.append(request)
        raise AssertionError("Groq request escaped without native four-limit tracking")

    adapter = provider(grant, capacity, forbidden)
    adapter.groq_capacity = None
    before = capacity.snapshot()
    try:
        with pytest.raises(ProviderExecutionDisabledError):
            await adapter.execute(ModelExecutionRequest(prompt="test", max_output_tokens=64))
    finally:
        await adapter._client.aclose()
    assert not calls and capacity.snapshot() == before


def completion(request):
    body = json.loads(request.content)
    return httpx.Response(
        200,
        json={
            "model": body["model"],
            "choices": [
                {"message": {"role": "assistant", "content": "answer"}, "finish_reason": "stop"}
            ],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1},
        },
    )


@pytest.mark.parametrize("cost", [0, 0.0, 0.01, -1, "0", False, None])
async def test_openrouter_rejects_contradictory_or_malformed_free_cost(capacity, cost):
    from app.model_providers.errors import QuotaExhaustedError

    grant = allowance(provider="openrouter", integration="openrouter", models={"vendor/model:free"})
    capacity.configure([grant])

    def respond(request):
        body = completion(request).json()
        body["usage"]["cost"] = cost
        return httpx.Response(200, json=body)

    adapter = provider(grant, capacity, respond)
    request = ModelExecutionRequest(prompt="test", max_output_tokens=64)
    try:
        if type(cost) in (int, float) and cost == 0:
            assert (await adapter.execute(request)).content == "answer"
        else:
            with pytest.raises(QuotaExhaustedError) as error:
                await adapter.execute(request)
            assert not error.value.retryable
            assert not capacity.available(grant, adapter.default_model)
    finally:
        await adapter._client.aclose()


async def test_groq_rejects_another_allowed_model_before_capacity_settlement(capacity):
    from unittest.mock import Mock

    grant = allowance(models=["model", "other-model"])
    capacity.configure([grant])

    def substituted(request):
        body = completion(request).json()
        body["model"] = "other-model"
        return httpx.Response(200, json=body)

    adapter = provider(grant, capacity, substituted)
    adapter.groq_capacity.complete = Mock()
    try:
        with pytest.raises(MalformedProviderResponseError):
            await adapter.execute(
                ModelExecutionRequest(prompt="test", model="model", max_output_tokens=64)
            )
        adapter.groq_capacity.complete.assert_not_called()
    finally:
        await adapter._client.aclose()


def test_campaign_ci_runs_every_required_validation_job_on_standard_runners():
    import yaml

    root = Path(__file__).resolve().parents[3]
    workflows = list((root / ".github" / "workflows").glob("*.y*ml"))
    assert [path.name for path in workflows] == ["ci.yml"]
    workflow = yaml.load(workflows[0].read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"push", "pull_request", "workflow_dispatch"}
    assert set(workflow["jobs"]) == {
        "backend-static",
        "backend-migrations",
        "backend-tests",
        "backend-git-linux",
        "backend",
        "frontend",
        "repository-integrity",
        "runtime-browser",
    }
    assert workflow["jobs"]["backend-tests"]["strategy"]["matrix"]["shard"] == [
        "runtime",
        "autonomy",
        "models",
        "system",
    ]
    assert set(workflow["jobs"]["backend"]["needs"]) == {
        "backend-static",
        "backend-migrations",
        "backend-tests",
        "backend-git-linux",
    }
    for name, job in workflow["jobs"].items():
        assert job.get("if") == ("always()" if name == "backend" else None), name
        assert job["runs-on"] in {"windows-latest", "ubuntu-latest"}, name


@pytest.mark.parametrize("configured", [False, True])
def test_free_only_doctor_never_probes_or_claims_account_verification(configured):
    from dataclasses import asdict
    from types import SimpleNamespace

    from app.diagnostics.checks import check_provider
    from app.diagnostics.models import CheckStatus

    settings = Settings(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps(
            [allowance().model_dump(mode="json")] if configured else []
        ),
    )

    def forbidden_probe(_):
        pytest.fail("read-only free capacity diagnostics must not contact a provider")

    result = check_provider(SimpleNamespace(settings=settings), provider_health=forbidden_probe)
    assert result.status == (CheckStatus.DEGRADED if configured else CheckStatus.BLOCKED)
    assert "no cloud probe performed" in result.reason
    assert result.identifiers["freeAllowanceRecords"] == int(configured)
    assert "verified-account" not in json.dumps(asdict(result))


@pytest.mark.parametrize(
    "mode,has_key",
    [("disabled", False), ("disabled", True), ("free_only", False), ("free_only", True)],
)
def test_factory_requires_mode_and_credentials_even_with_allowance(
    capacity, monkeypatch, mode, has_key
):
    grant = allowance()
    monkeypatch.delenv(grant.credential_env, raising=False)
    if has_key:
        monkeypatch.setenv(grant.credential_env, "test-key")
    settings = Settings(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE=mode,
        JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps([grant.model_dump(mode="json")]),
    )
    assert build_provider_registry(settings, capacity.sessions).list() == []
    assert capacity.snapshot() == []


@pytest.mark.parametrize("mode", ["disabled", "local_only", "free_only"])
def test_cloud_activation_without_allowances_is_invalid(mode):
    with pytest.raises(ValidationError, match="cloud activation requires"):
        Settings(
            _env_file=None,
            JARVIS_MODEL_EXECUTION_MODE=mode,
            JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True,
        )


def test_separate_activation_still_requires_credential(capacity, monkeypatch):
    grant = allowance()
    settings = Settings(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True,
        JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps([grant.model_dump(mode="json")]),
    )
    monkeypatch.delenv(grant.credential_env, raising=False)
    assert build_provider_registry(settings, capacity.sessions).list() == []
    monkeypatch.setenv(grant.credential_env, "test-key")
    assert len(build_provider_registry(settings, capacity.sessions).list()) == 1


@pytest.mark.parametrize("byok_disabled", [False, True])
def test_openrouter_registry_requires_verified_byok_disabled(capacity, monkeypatch, byok_disabled):
    grant = allowance(provider="openrouter", integration="openrouter", models={"vendor/model:free"})
    monkeypatch.setenv(grant.credential_env, "test-key")
    settings = Settings(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True,
        JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED=byok_disabled,
        JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps([grant.model_dump(mode="json")]),
    )
    routes = build_provider_registry(settings, capacity.sessions).list()
    assert [route.name for route in routes] == (["openrouter"] if byok_disabled else [])
    if routes:
        payload = routes[0].completion_payload(ModelExecutionRequest(prompt="fixture"))
        assert payload["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
        assert payload["provider"]["allow_fallbacks"] is False


@pytest.mark.parametrize("leak", ["content", "header", "model"])
async def test_hosted_completion_rejects_credential_echo_and_unverified_model(capacity, leak):
    grant = allowance()
    capacity.configure([grant])

    def unsafe(request):
        response = completion(request)
        body = response.json()
        headers = {}
        if leak == "content":
            body["choices"][0]["message"]["content"] = "test-key"
        elif leak == "header":
            headers["x-request-id"] = "test-key"
        else:
            body["model"] = "unverified-model"
        return httpx.Response(200, json=body, headers=headers)

    adapter = provider(grant, capacity, unsafe)
    try:
        with pytest.raises(MalformedProviderResponseError) as raised:
            await adapter.execute(ModelExecutionRequest(prompt="test"))
        assert "test-key" not in str(raised.value)
        assert capacity.snapshot()[0]["remaining_requests"] == 4
    finally:
        await adapter._client.aclose()


@pytest.mark.parametrize("field", ["billing_enabled", "automatic_recharge", "credit_consumption"])
def test_billable_or_credit_boundaries_are_rejected(field):
    with pytest.raises(ValidationError):
        allowance(**{field: True})


def test_missing_quota_and_zero_prices_never_authorize_cloud(monkeypatch):
    value = allowance().model_dump(mode="json")
    del value["remaining_requests"]
    with pytest.raises(ValidationError):
        FreeAllowance.model_validate(value)
    monkeypatch.setenv("TEST_FREE_KEY", "test-key")
    settings = Settings(
        _env_file=None,
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_PRICING_JSON='{"groq":{"model":{"input_per_million_usd":0,"output_per_million_usd":0}}}',
    )
    assert build_provider_registry(settings).list() == []


def test_unknown_execution_modes_and_paid_openrouter_models_are_rejected():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, JARVIS_MODEL_EXECUTION_MODE="paid_fallback")
    with pytest.raises(ValidationError):
        allowance(integration="openrouter", models=["paid-model"])


def test_configuration_prohibits_account_rotation():
    first = allowance("one")
    second = allowance("two", account_id="another-account")
    with pytest.raises(ValidationError, match="account rotation"):
        Settings(
            _env_file=None,
            JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps(
                [first.model_dump(mode="json"), second.model_dump(mode="json")]
            ),
        )


def test_shared_models_and_integrations_do_not_refill_a_bucket(capacity):
    first = allowance(remaining_requests=2)
    second = first.model_copy(update={"provider": "other", "models": frozenset({"other-model"})})
    capacity.configure([first, second])
    capacity.reserve(first, "model")
    capacity.reserve(second, "other-model")
    capacity.configure([first, second])
    assert not capacity.available(first, "model")
    assert not capacity.available(second, "other-model")
    with pytest.raises(QuotaExhaustedError):
        capacity.reserve(first, "model")


def test_concurrent_reservations_cannot_oversubscribe(capacity):
    grant = allowance(remaining_requests=3)
    capacity.configure([grant])

    def attempt(_):
        try:
            FreeCapacityRepository(capacity.sessions).reserve(grant, "model")
            return 1
        except QuotaExhaustedError:
            return 0

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(attempt, range(20))) == 3


def test_concurrent_startup_and_reload_never_refund_reservations(capacity):
    grant = allowance(remaining_requests=7)

    def start_and_reserve(_):
        repository = FreeCapacityRepository(capacity.sessions)
        repository.configure([grant])
        try:
            repository.reserve(grant, "model")
            return 1
        except QuotaExhaustedError:
            return 0

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(start_and_reserve, range(30))) == 7
    assert capacity.snapshot()[0]["remaining_requests"] == 0


def test_shifted_window_cannot_refill_before_verified_reset(capacity):
    grant = allowance()
    capacity.configure([grant])
    capacity.exhaust(grant)
    shifted = grant.model_copy(
        update={
            "window_start": datetime.now(UTC) - timedelta(minutes=1),
            "verified_at": datetime.now(UTC),
        }
    )
    capacity.configure([shifted])
    assert not capacity.available(shifted, "model")
    assert capacity.snapshot()[0]["remaining_requests"] == 0


def test_verified_actual_reset_allows_a_new_window(capacity):
    now = datetime.now(UTC)
    expired = allowance(
        window_start=now - timedelta(hours=2),
        resets_at=now - timedelta(seconds=1),
        verified_at=now - timedelta(minutes=1),
    )
    capacity.configure([expired])
    capacity.exhaust(expired)
    renewed = allowance(window_start=expired.resets_at, verified_at=now)
    capacity.configure([renewed])
    assert capacity.available(renewed, "model")


def test_expiry_and_unverified_models_block_before_reservation(capacity):
    grant = allowance()
    capacity.configure([grant])
    with pytest.raises(ProviderExecutionDisabledError):
        capacity.reserve(grant, "unknown")
    with pytest.raises(ProviderExecutionDisabledError):
        capacity.reserve(
            grant.model_copy(update={"valid_until": datetime.now(UTC) - timedelta(seconds=1)}),
            "model",
        )
    assert capacity.snapshot()[0]["remaining_requests"] == 5


def test_shared_evidence_must_agree(capacity):
    grant = allowance()
    with pytest.raises(ValueError):
        capacity.configure(
            [grant, grant.model_copy(update={"provider": "other", "remaining_requests": 50})]
        )


@pytest.mark.parametrize("integration", ["gemini", "groq", "openrouter", "cloudflare"])
async def test_compatible_free_integrations_complete_mock_requests(
    capacity, integration, monkeypatch
):
    from app.provider_configuration import cloudflare_onboarding

    async def workers_capacity(account, key, required_requests):
        assert account == "a" * 32 and key.get_secret_value() == "test-key"
        assert required_requests == 1
        return True

    monkeypatch.setattr(cloudflare_onboarding, "verify_workers_capacity", workers_capacity)
    grant = allowance(
        integration=integration,
        account_id="a" * 32 if integration == "cloudflare" else "verified-account",
        models=["model:free"] if integration == "openrouter" else ["model"],
    )
    capacity.configure([grant])
    adapter = provider(grant, capacity, completion)
    response = await adapter.execute(ModelExecutionRequest(prompt="test", max_output_tokens=256))
    assert response.content == "answer"
    assert capacity.snapshot()[0]["remaining_requests"] == 4
    await adapter._client.aclose()


@pytest.mark.parametrize("returned_model", [None, "another-verified-model"])
async def test_verified_dispatch_requires_exact_returned_model(capacity, returned_model):
    grant = allowance(integration="gemini", models=["model", "another-verified-model"])
    capacity.configure([grant])
    calls = []

    def substitute(request):
        calls.append(request)
        payload = completion(request).json()
        if returned_model is None:
            payload.pop("model")
        else:
            payload["model"] = returned_model
        return httpx.Response(200, json=payload)

    adapter = provider(grant, capacity, substitute)
    try:
        with pytest.raises(MalformedProviderResponseError, match="confirm the exact model"):
            await adapter.execute(ModelExecutionRequest(prompt="test", model="model"))
    finally:
        await adapter._client.aclose()
    assert len(calls) == 1
    assert capacity.snapshot()[0]["remaining_requests"] == 4


@pytest.mark.parametrize(
    "base_url",
    ["http://127.0.0.1:11434/v1/", "http://localhost:11434/v1/", "http://[::1]:11434/v1/"],
)
async def test_free_only_loopback_compatible_routes_without_cloud_allowance(base_url):
    from types import SimpleNamespace

    calls = []

    def local_completion(request):
        calls.append(request.url.host)
        return completion(request)

    def cloud_quota_forbidden(*args, **kwargs):
        pytest.fail("Trusted loopback inference must not require or reserve a cloud allowance.")

    async with httpx.AsyncClient(
        base_url=base_url, transport=httpx.MockTransport(local_completion)
    ) as client:
        adapter = OpenAICompatibleProvider(
            name="local-compatible",
            base_url=base_url,
            api_key=SecretStr("local-fixture-key"),
            default_model="local-model",
            execution_mode="free_only",
            health_strategy=HealthCheckStrategy.CONFIGURATION,
            free_capacity=SimpleNamespace(
                available=cloud_quota_forbidden, reserve=cloud_quota_forbidden
            ),
            client=client,
        )
        assert adapter.is_local and adapter.free_eligible("local-model")
        router = ModelRouter(
            ProviderRegistry([adapter]), RetryExecutor(RetryPolicy(maximum_attempts=1))
        )
        response = await router.execute(
            request=ModelExecutionRequest(prompt="local fixture"),
            requirements=RoutingRequirements(requested_provider=adapter.name, allow_remote=False),
            budget=TaskBudget(maximum_requests=1, maximum_output_tokens=2048),
        )
    assert response.content == "answer" and len(calls) == 1


@pytest.mark.parametrize("mode", ["disabled", "free_only"])
async def test_remote_compatible_without_allowance_remains_ineligible(mode):
    def forbidden(request):
        pytest.fail("A remote endpoint without verified allowance must never be contacted.")

    base_url = "https://example.invalid/v1/"
    async with httpx.AsyncClient(
        base_url=base_url, transport=httpx.MockTransport(forbidden)
    ) as client:
        adapter = OpenAICompatibleProvider(
            name="unverified-remote",
            base_url=base_url,
            api_key=SecretStr("fixture-key"),
            default_model="model",
            execution_mode=mode,
            client=client,
        )
        assert not adapter.is_local and not adapter.free_eligible("model")
        with pytest.raises(ProviderExecutionDisabledError):
            await adapter.execute(ModelExecutionRequest(prompt="fixture"))


async def test_hard_quota_switches_accounts_and_persists_all_exhaustion(capacity):
    first = allowance("first")
    same = first.model_copy(update={"provider": "same-account"})
    second = allowance("second", integration="gemini", account_id="second-account")
    capacity.configure([first, same, second])
    calls = []

    def exhausted(request):
        calls.append(request.url.host)
        return httpx.Response(429, json={"error": {"code": "insufficient_quota"}})

    adapters = [
        provider(first, capacity, exhausted),
        provider(same, capacity, completion),
        provider(second, capacity, completion),
    ]
    router = ModelRouter(ProviderRegistry(adapters), RetryExecutor(RetryPolicy(maximum_attempts=1)))
    requirements = RoutingRequirements(
        allow_remote=True,
        prefer_local=False,
        allow_fallback=True,
        allow_quota_fallback=True,
        maximum_fallbacks=2,
    )
    dispatches = []

    async def dispatch(provider_name, model):
        dispatches.append("persisted-dispatch")

    response = await router.execute(
        request=ModelExecutionRequest(prompt="test"),
        requirements=requirements,
        budget=TaskBudget(maximum_requests=2),
        before_dispatch=dispatch,
    )
    assert response.provider == "second"
    assert len(calls) == 1
    assert not capacity.available(same, "model")
    assert len(dispatches) == 2  # The stale shared-account candidate consumes no dispatch.
    capacity.exhaust(second)
    restarted = FreeCapacityRepository(capacity.sessions)
    restarted.configure([first, same, second])
    with pytest.raises(QuotaExhaustedError):
        await router.execute(
            request=ModelExecutionRequest(prompt="test"),
            requirements=requirements,
            budget=TaskBudget(maximum_requests=3),
        )
    for adapter in adapters:
        await adapter._client.aclose()


async def test_unverified_or_wrong_endpoint_never_creates_client(capacity):
    with pytest.raises(Exception, match="allowance does not match"):
        OpenAICompatibleProvider(
            name="groq",
            base_url="https://api.openai.com/v1",
            api_key=SecretStr("test-key"),
            default_model="model",
            execution_mode="free_only",
            free_allowance=allowance(),
            free_capacity=capacity,
        )
    adapter = OpenAICompatibleProvider(
        name="paid",
        base_url="https://api.openai.com/v1",
        api_key=SecretStr("test-key"),
        default_model="model",
        execution_mode="free_only",
    )
    with pytest.raises(ProviderExecutionDisabledError):
        await adapter.execute(ModelExecutionRequest(prompt="test"))
    assert adapter._client is None


def chatgpt_session(**updates):
    return ChatGPTSession(
        subject="verified-account",
        client_id="oaiapp_test",
        host_id="host",
        scopes=frozenset({"resource.invoke", "chatgpt.tokens.use.direct"}),
        expires_at=time.time() + 3600,
        access_token="oauth-access",
        refresh_token="oauth-refresh",
        id_token="signed-id",
        **updates,
    )


@pytest.mark.parametrize("leak", [None, "access_token", "refresh_token", "id_token"])
async def test_chatgpt_plan_responses_use_oauth_and_require_completed_event(capacity, leak):
    grant = allowance(integration="chatgpt")
    capacity.configure([grant])
    calls = []

    def stream(request):
        calls.append(request)
        payload = json.loads(request.content)
        assert payload["store"] is False and payload["stream"] is True
        assert "max_output_tokens" not in payload and "temperature" not in payload
        assert request.headers["authorization"] == "Bearer oauth-access"
        event = {
            "type": "response.completed",
            "response": {
                "status": "completed",
                "model": "model",
                "output": [
                    {"type": "message", "content": [{"type": "output_text", "text": "answer"}]}
                ],
                "usage": {"input_tokens": 1, "output_tokens": 1},
            },
        }
        if leak:
            event["response"]["output"][0]["content"][0]["text"] = getattr(
                chatgpt_session(), leak
            ).get_secret_value()
        return httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")

    async with httpx.AsyncClient(transport=httpx.MockTransport(stream)) as client:
        adapter = ChatGPTPlanProvider(grant, capacity, chatgpt_session(), client=client)
        if leak:
            with pytest.raises(MalformedProviderResponseError, match="contains a credential"):
                await adapter.execute(ModelExecutionRequest(prompt="test", max_output_tokens=20))
        else:
            assert (
                await adapter.execute(ModelExecutionRequest(prompt="test", max_output_tokens=20))
            ).content == "answer"
        assert str(calls[0].url) == "https://api.openai.com/v1/responses"
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text="data: {}\n\n"))
    ) as client:
        adapter = ChatGPTPlanProvider(grant, capacity, chatgpt_session(), client=client)
        with pytest.raises(MalformedProviderResponseError):
            await adapter.execute(ModelExecutionRequest(prompt="test"))


def test_identity_without_plan_scope_cannot_infer(capacity):
    session = chatgpt_session()
    session.scopes = frozenset({"openid"})
    with pytest.raises(AuthenticationError):
        ChatGPTPlanProvider(allowance(integration="chatgpt"), capacity, session)


async def test_expired_session_blocks_catalog_before_network(capacity):
    session = chatgpt_session()
    calls = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: calls.append(r))
    ) as client:
        adapter = ChatGPTPlanProvider(
            allowance(integration="chatgpt"), capacity, session, client=client
        )
        session.expires_at = time.time() - 1
        with pytest.raises(AuthenticationError):
            await adapter.list_models()
    assert not calls


async def test_subscription_stream_quota_failure_disables_shared_bucket(capacity):
    grant = allowance(integration="chatgpt")
    capacity.configure([grant])
    event = {"type": "response.failed", "response": {"error": {"code": "insufficient_quota"}}}
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda _: httpx.Response(200, text="data: " + json.dumps(event) + "\n\n")
        )
    ) as client:
        adapter = ChatGPTPlanProvider(grant, capacity, chatgpt_session(), client=client)
        with pytest.raises(QuotaExhaustedError):
            await adapter.execute(ModelExecutionRequest(prompt="test"))
    assert not capacity.available(grant, "model")


def test_credentials_roundtrip_in_protected_storage(tmp_path):
    path = tmp_path / "session.bin"
    session = chatgpt_session()
    save_session(path, session)
    assert load_session(path).access_token == session.access_token
    assert "oauth-access" not in repr(session)
    import os

    if os.name == "nt":
        assert b"oauth-access" not in path.read_bytes()


async def test_oauth_bad_state_and_replay_never_exchange_tokens():
    pending = PendingSignIn("host", "http://127.0.0.1:1455/auth/callback")
    calls = []
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: calls.append(r))
    ) as client:
        with pytest.raises(AuthenticationError):
            await pending.complete({"state": "bad", "code": "code"}, client)
        with pytest.raises(AuthenticationError):
            await pending.complete({"state": pending.state, "error": "access_denied"}, client)
        with pytest.raises(AuthenticationError):
            await pending.complete(
                {"state": pending.state, "code": "code", "client_id": "oaiapp_test"}, client
            )
    assert not calls


async def test_codex_included_subscription_path_with_mock_transport(capacity):
    grant = allowance(integration="codex")
    capacity.configure([grant])

    class Transport:
        async def infer(self, request, verified_grant):
            assert verified_grant.credit_consumption is False
            return "included response"

    adapter = CodexProvider(grant, capacity, transport=Transport())
    assert (
        await adapter.execute(ModelExecutionRequest(prompt="test"))
    ).content == "included response"
    assert not adapter.is_local


def test_codex_inherited_tools_and_paid_providers_are_rejected():
    safe = {
        "features": {
            "shell_tool": False,
            "unified_exec": False,
            "code_mode": False,
            "apply_patch_freeform": False,
            "shell_snapshot": False,
            "view_image": False,
            "code_mode_host": False,
            "hooks": False,
        },
        "apps": {"_default": {"enabled": False}},
    }
    require_safe_config(safe)
    for extra in [
        {"mcp_servers": {"external": {}}},
        {"hooks": ["command"]},
        {"plugins": {"plugin": {}}},
        {"model_provider": "paid"},
    ]:
        with pytest.raises(ProviderExecutionDisabledError):
            require_safe_config({**safe, **extra})


async def test_no_verified_capacity_pauses_real_worker_with_recovery_checkpoint(tmp_path):
    from tests.test_autonomous_worker import FakeRouter, worker_fixture

    app, client, _, worker = worker_fixture(
        tmp_path, router=FakeRouter([]), run_id="run-free-pause"
    )
    try:
        service = app.state.autonomous_worker_service
        service.settings.model_execution_mode = "free_only"
        service.router = ModelRouter(
            ProviderRegistry(), RetryExecutor(RetryPolicy(maximum_attempts=1))
        )
        result = await service.run_once(worker.id)
        assert result.failureCode == "free_capacity_unavailable"
        runtime = app.state.agent_runtime_service.repository.load_run("run-free-pause")
        assert runtime.state == "paused"
        assert result.requestCount == 0
        assert app.state.repository.tasks["task-demo"].status == "under_review"
        assert runtime.latest_checkpoint_id is not None
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize("invalid", ["nonce", "aud", "signature", "scope"])
async def test_oauth_cryptographically_rejects_untrusted_identity_and_permissions(invalid):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
    public["kid"] = "test-key-id"
    pending = PendingSignIn("host", "http://127.0.0.1:1455/auth/callback")
    claims = {
        "iss": "https://auth.openai.com",
        "aud": "oaiapp_test",
        "sub": "verified-account",
        "exp": int(time.time()) + 3600,
        "nonce": pending.nonce,
    }
    if invalid in {"nonce", "aud"}:
        claims[invalid] = "untrusted"
    signing = (
        rsa.generate_private_key(public_exponent=65537, key_size=2048)
        if invalid == "signature"
        else key
    )
    signed = jwt.encode(claims, signing, algorithm="RS256", headers={"kid": "test-key-id"})

    def exchange(request):
        if request.url.path.endswith("/oauth/token"):
            return httpx.Response(
                200,
                json={
                    "id_token": signed,
                    "access_token": "private-access",
                    "refresh_token": "private-refresh",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                    "scope": "openid"
                    if invalid == "scope"
                    else "resource.invoke chatgpt.tokens.use.direct",
                },
            )
        if request.url.path.endswith("openid-configuration"):
            return httpx.Response(
                200, json={"jwks_uri": "https://auth.openai.com/.well-known/jwks.json"}
            )
        return httpx.Response(200, json={"keys": [public]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(exchange)) as client:
        with pytest.raises(AuthenticationError) as raised:
            await pending.complete(
                {"code": "authorization", "state": pending.state, "client_id": "oaiapp_test"},
                client,
            )
        assert "private-access" not in str(raised.value)


@pytest.mark.parametrize(
    "credit_status", ["absent", "unknown", "paid", "unlimited", "safe", "no_delta"]
)
async def test_native_codex_rpc_checks_subscription_then_collects_final_usage(credit_status):
    from app.model_providers.codex_transport import CodexStdioTransport

    messages = [
        {"id": 1, "result": {}},
        {
            "id": 2,
            "result": {
                "config": {
                    "features": {
                        "shell_tool": False,
                        "unified_exec": False,
                        "code_mode": False,
                        "apply_patch_freeform": False,
                        "shell_snapshot": False,
                        "view_image": False,
                        "code_mode_host": False,
                        "hooks": False,
                    },
                    "apps": {"_default": {"enabled": False}},
                }
            },
        },
        {
            "id": 3,
            "result": {
                "account": {"type": "chatgpt", "email": "verified-account", "planType": "plus"}
            },
        },
        {
            "id": 4,
            "result": {
                "rateLimitsByLimitId": {
                    "account-free": {
                        "limitId": "account-free",
                        "primary": {"usedPercent": 5},
                        **(
                            {}
                            if credit_status == "absent"
                            else {
                                "credits": {
                                    "hasCredits": None
                                    if credit_status == "unknown"
                                    else credit_status == "paid",
                                    "unlimited": credit_status == "unlimited",
                                }
                            }
                        ),
                    }
                }
            },
        },
        {"id": 5, "result": {"thread": {"id": "thread"}}},
        {"id": 6, "result": {"turn": {"id": "turn"}}},
        {
            "method": "item/agentMessage/delta",
            "params": {"threadId": "thread", "turnId": "turn", "delta": "commentary"},
        },
        {
            "method": "item/completed",
            "params": {
                "threadId": "thread",
                "turnId": "turn",
                "item": {"type": "agentMessage", "phase": "final_answer", "text": "final"},
            },
        },
        {
            "method": "thread/tokenUsage/updated",
            "params": {
                "threadId": "thread",
                "tokenUsage": {"last": {"inputTokens": 10, "outputTokens": 20}},
            },
        },
        {
            "method": "turn/completed",
            "params": {"threadId": "thread", "turn": {"status": "completed"}},
        },
    ]
    sent = []

    class Input:
        def write(self, data):
            sent.append(json.loads(data))

        async def drain(self):
            pass

    class Output:
        async def readline(self):
            return (json.dumps(messages.pop(0)) + "\n").encode()

    class Process:
        stdin = Input()
        stdout = Output()

    if credit_status == "no_delta":
        messages[:] = [m for m in messages if m.get("method") != "item/agentMessage/delta"]
    if credit_status not in {"safe", "no_delta"}:
        with pytest.raises(ProviderExecutionDisabledError, match="credit status"):
            await CodexStdioTransport()._conversation(
                Process(),
                ModelExecutionRequest(prompt="test"),
                allowance(integration="codex"),
                "/tmp/isolated",
            )
        assert "turn/start" not in [message["method"] for message in sent]
        return
    result = await CodexStdioTransport()._conversation(
        Process(),
        ModelExecutionRequest(prompt="test"),
        allowance(integration="codex"),
        "/tmp/isolated",
    )
    assert result == {"content": "final", "input_tokens": 10, "output_tokens": 20}
    assert [message["method"] for message in sent] == [
        "initialize",
        "initialized",
        "config/read",
        "account/read",
        "account/rateLimits/read",
        "thread/start",
        "turn/start",
    ]


@pytest.mark.parametrize("retry_same_provider", [False, True])
@pytest.mark.parametrize("activation", ["disabled", "enabled", "revoked"])
async def test_real_worker_switches_free_providers_without_local_model(
    tmp_path, retry_same_provider, activation
):
    from tests.test_autonomous_worker import VALID_RESULT, FakeRouter, worker_fixture

    app, client, _, worker = worker_fixture(
        tmp_path, router=FakeRouter([]), run_id="run-free-switch"
    )
    adapters = []
    try:
        service = app.state.autonomous_worker_service
        service.settings.model_execution_mode = "free_only"
        service.settings.model_verified_cloud_enabled = activation != "disabled"
        first = allowance(
            "local-fake",
            integration="gemini" if retry_same_provider else "groq",
            models=["fixture-model"],
        )
        second = allowance(
            "second", integration="gemini", account_id="second-account", models=["fixture-model"]
        )
        repository = FreeCapacityRepository(service.executions.sessions)
        repository.configure([first, second])

        def plan(request):
            return httpx.Response(
                200,
                json={
                    "model": "fixture-model",
                    "choices": [
                        {
                            "message": {"role": "assistant", "content": json.dumps(VALID_RESULT)},
                            "finish_reason": "stop",
                        }
                    ],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 20},
                },
            )

        attempts = 0

        def retry_plan(request):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx.Response(503, json={"error": {"code": "temporarily_unavailable"}})
            return plan(request)

        adapters = (
            [provider(first, repository, retry_plan)]
            if retry_same_provider
            else [
                provider(
                    first,
                    repository,
                    lambda _: httpx.Response(429, json={"error": {"code": "insufficient_quota"}}),
                ),
                provider(second, repository, plan),
            ]
        )
        service.router = ModelRouter(
            ProviderRegistry(adapters),
            RetryExecutor(
                RetryPolicy(
                    maximum_attempts=2 if retry_same_provider else 1,
                    initial_backoff_seconds=0,
                    maximum_backoff_seconds=0,
                )
            ),
        )
        if activation == "revoked":
            original_health = adapters[0].health_check

            async def revoke_during_selection():
                health = await original_health()
                service.settings.model_verified_cloud_enabled = False
                return health

            adapters[0].health_check = revoke_during_selection
        result = await service.run_once(worker.id)
        if activation != "enabled":
            assert result.failureCode in {"free_capacity_unavailable", "model_execution_disabled"}
            assert result.requestCount == 0
            assert repository.available(first, "fixture-model")
            assert attempts == 0
            return
        assert result.stage == "completed"
        assert result.requestCount == 2
        assert result.provider == ("local-fake" if retry_same_provider else "second")
        assert repository.available(first, "fixture-model") == retry_same_provider
        from sqlalchemy import select

        from app.db.models import OutboxEventRow

        with service.executions.sessions() as session:
            failures = list(
                session.scalars(
                    select(OutboxEventRow).where(OutboxEventRow.event_type == "model.call.failed")
                )
            )
            assert len(failures) == 1
            assert failures[0].envelope["payload"]["requestCount"] == 1
            assert failures[0].envelope["payload"]["failureCategory"] == (
                "transient_provider_failure" if retry_same_provider else "hard_quota_exhausted"
            )
        assert (
            app.state.agent_runtime_service.repository.load_run("run-free-switch").state
            == "succeeded"
        )
        assert all(not adapter.is_local for adapter in adapters)
    finally:
        for adapter in adapters:
            await adapter._client.aclose()
        client.__exit__(None, None, None)


async def test_all_failed_dispatches_keep_distinct_durable_evidence(tmp_path):
    from sqlalchemy import select

    from app.db.models import OutboxEventRow
    from tests.test_autonomous_worker import FakeRouter, worker_fixture

    app, client, _, worker = worker_fixture(
        tmp_path, router=FakeRouter([]), run_id="run-free-failures"
    )
    adapters = []
    try:
        service = app.state.autonomous_worker_service
        service.settings.model_execution_mode = "free_only"
        service.settings.model_verified_cloud_enabled = True
        first = allowance("local-fake", models=["fixture-model"])
        second = allowance(
            "second", integration="gemini", account_id="second-account", models=["fixture-model"]
        )
        repository = FreeCapacityRepository(service.executions.sessions)
        repository.configure([first, second])
        adapters = [
            provider(
                grant,
                repository,
                lambda _: httpx.Response(429, json={"error": {"code": "insufficient_quota"}}),
            )
            for grant in (first, second)
        ]
        service.router = ModelRouter(
            ProviderRegistry(adapters), RetryExecutor(RetryPolicy(maximum_attempts=1))
        )
        result = await service.run_once(worker.id)
        assert result.failureCode == "free_capacity_unavailable" and result.requestCount == 2
        with service.executions.sessions() as session:
            failures = list(
                session.scalars(
                    select(OutboxEventRow)
                    .where(OutboxEventRow.event_type == "model.call.failed")
                    .order_by(OutboxEventRow.sequence_number)
                )
            )
            assert [
                (row.envelope["payload"]["provider"], row.envelope["payload"]["requestCount"])
                for row in failures
            ] == [("local-fake", 1), ("second", 2)]
            assert all(
                row.envelope["payload"]["failureCategory"] == "hard_quota_exhausted"
                for row in failures
            )
    finally:
        for adapter in adapters:
            await adapter._client.aclose()
        client.__exit__(None, None, None)


@pytest.mark.parametrize("reported_model", [None, "vendor/unapproved"])
async def test_kilo_requires_isolated_guard_and_exact_response_model(capacity, reported_model):
    from app.model_providers.errors import ProviderConfigurationError
    from app.models.ai_capacity import KiloManualAllowance

    model = "vendor/fixture:free"
    grant = KiloManualAllowance.model_validate(
        {
            **allowance(provider="kilo", models={model}).model_dump(),
            "integration": "kilo",
            "external_billing_enabled": False,
        }
    )
    capacity.configure([grant])
    base_url = "https://ai-gateway.kilo.ai/api/v1/"

    def respond(request):
        assert str(request.url) == base_url + "chat/completions"
        data = {"choices": [{"message": {"content": "fixture answer"}}]}
        if reported_model is not None:
            data["model"] = reported_model
        return httpx.Response(200, json=data)

    async with httpx.AsyncClient(
        base_url=base_url, transport=httpx.MockTransport(respond), trust_env=False
    ) as client:
        options = {
            "name": "kilo",
            "base_url": base_url,
            "api_key": SecretStr("test-key"),
            "default_model": model,
            "execution_mode": "free_only",
            "free_allowance": grant,
            "free_capacity": capacity,
            "client": client,
        }
        with pytest.raises(ProviderConfigurationError, match="isolated manual"):
            OpenAICompatibleProvider(**options)
        provider = OpenAICompatibleProvider(
            **options, strict_screening=True, configuration_guard=lambda: True
        )
        with pytest.raises(MalformedProviderResponseError):
            await provider.execute(
                ModelExecutionRequest(prompt="Synthetic test.", model=model, max_output_tokens=32)
            )
    assert capacity.snapshot()[0]["remaining_requests"] == grant.remaining_requests - 1


async def test_aihubmix_trial_notice_exhausts_existing_weighted_bucket(capacity):
    from app.models.ai_capacity import AIHubMixManualAllowance

    model = "sample-free"
    grant = AIHubMixManualAllowance.model_validate(
        {
            **allowance(provider="aihubmix", models={model}).model_dump(
                exclude={"window_start", "resets_at"}
            ),
            "integration": "aihubmix",
            "fallback_disabled": True,
            "request_weight": 3,
        }
    )
    capacity.configure([grant])
    with pytest.raises(QuotaExhaustedError):
        capacity.reserve(grant, model, required_requests=2)
    assert capacity.snapshot()[0]["remaining_requests"] == 5
    base_url = compatible_endpoint(grant)

    def respond(_):
        return httpx.Response(
            200,
            json={
                "model": model,
                "choices": [
                    {
                        "message": {
                            "content": "Accounts that have not been recharged can only try 10 times."
                        }
                    }
                ],
            },
        )

    async with httpx.AsyncClient(
        base_url=base_url, transport=httpx.MockTransport(respond), trust_env=False
    ) as client:
        provider = OpenAICompatibleProvider(
            name=grant.provider,
            base_url=base_url,
            api_key=SecretStr("test-key"),
            default_model=model,
            execution_mode="free_only",
            free_allowance=grant,
            free_capacity=capacity,
            client=client,
            strict_screening=True,
            configuration_guard=lambda: True,
        )
        with pytest.raises(QuotaExhaustedError):
            await provider.execute(
                ModelExecutionRequest(prompt="Synthetic fixture", max_output_tokens=32)
            )
    capacity.configure([grant.model_copy(update={"remaining_requests": 10})])
    assert not capacity.available(grant, model)
    with pytest.raises(QuotaExhaustedError):
        capacity.reserve(grant, model)

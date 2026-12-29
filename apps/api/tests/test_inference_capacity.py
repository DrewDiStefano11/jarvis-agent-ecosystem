"""Durable shared native inference slots with deterministic providers."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

from app.db.models import SystemStateRow
from app.db.session import create_database_engine, create_session_factory
from app.model_providers.budget import TaskBudget
from app.model_providers.contracts import ModelExecutionRequest
from app.model_providers.errors import (
    BudgetExceededError,
    ProviderExecutionDisabledError,
    ProviderUnavailableError,
)
from app.model_providers.inference_capacity import InferenceCapacity
from app.model_providers.registry import ProviderRegistry
from app.model_providers.retry import RetryExecutor, RetryPolicy
from app.model_providers.router import ModelRouter, RoutingRequirements
from tests.test_model_router import FakeProvider, _response


@pytest.fixture
def native(tmp_path, monkeypatch):
    url = f"sqlite:///{(tmp_path / 'inference.db').as_posix()}"
    monkeypatch.setenv("JARVIS_DATABASE_URL", url)
    command.upgrade(Config(str(Path(__file__).resolve().parents[1] / "alembic.ini")), "head")
    engine = create_database_engine(url)
    sessions = create_session_factory(engine)
    with sessions.begin() as session:
        session.add(SystemStateRow(id=1, event_session_id="fixture"))
    yield sessions, url
    engine.dispose()


def capacity(sessions, limit=1, *, wait_seconds=5, **kwargs):
    return InferenceCapacity(
        sessions, maximum=limit, resources=lambda: True, wait_seconds=wait_seconds, **kwargs
    )


def test_native_independent_connections_arbitrate_and_reduce(native):
    sessions, url = native
    other_engine = create_database_engine(url)
    try:
        first, other = capacity(sessions, 4), capacity(create_session_factory(other_engine), 4)
        with ThreadPoolExecutor(max_workers=8) as pool:
            claims = list(
                pool.map(lambda index: (first if index % 2 else other).try_acquire(1), range(8))
            )
        winners = [claim for claim in claims if claim is not None]
        assert len(winners) == 4
        lower = capacity(sessions)
        assert lower.snapshot().occupiedSlots == 4
        assert lower.try_acquire(1) is None
        for claim in winners:
            lower.release(claim)
        assert lower.snapshot().occupiedSlots == 0
        assert lower.try_acquire(1) is not None
    finally:
        other_engine.dispose()


def test_restart_expiry_and_old_owner_cannot_release_replacement(native):
    sessions, _ = native
    now = [datetime.now(UTC)]
    first = capacity(sessions, clock=lambda: now[0])
    original = first.try_acquire(1)
    restarted = capacity(sessions, clock=lambda: now[0])
    assert restarted.try_acquire(1) is None
    now[0] += timedelta(seconds=10)
    replacement = restarted.try_acquire(1)
    assert replacement is not None
    with pytest.raises(ProviderExecutionDisabledError):
        first.release(original)
    assert restarted.snapshot().occupiedSlots == 1
    restarted.release(replacement)


@pytest.mark.parametrize("limit", [1, 4])
async def test_two_routers_share_physical_call_slots(native, limit):
    sessions, _ = native
    active, maximum, callbacks = [0], [0], []
    enough = asyncio.Event()

    class FixtureProvider(FakeProvider):
        timeout_seconds = 8

        async def execute(self, request):
            active[0] += 1
            maximum[0] = max(maximum[0], active[0])
            if active[0] == limit:
                enough.set()
            await asyncio.wait_for(enough.wait(), 8)
            await asyncio.sleep(0.01)
            active[0] -= 1
            return _response(self.name, request.model)

    def router():
        gate = InferenceCapacity(sessions, maximum=limit, resources=lambda: True, wait_seconds=10)
        return ModelRouter(
            ProviderRegistry([FixtureProvider("fixture")]),
            RetryExecutor(RetryPolicy(maximum_attempts=1)),
            capacity=gate,
        )

    first, second = router(), router()

    async def called(provider, model):
        callbacks.append((provider, model))

    async def run(route):
        return await route.execute(
            request=ModelExecutionRequest(prompt="fixture"),
            requirements=RoutingRequirements(),
            budget=TaskBudget(maximum_requests=1),
            before_dispatch=called,
        )

    results = await asyncio.gather(*(run(first if i % 2 else second) for i in range(4)))
    assert len(results) == len(callbacks) == 4 and maximum[0] == limit
    assert first.capacity.snapshot().occupiedSlots == 0


async def test_resource_and_stop_refusal_never_calls_provider(native):
    sessions, _ = native
    calls = []

    async def operation():
        calls.append(True)

    gate = InferenceCapacity(sessions, maximum=1, resources=lambda: False, wait_seconds=0.01)
    with pytest.raises(BudgetExceededError):
        await gate.run(operation, timeout_seconds=1)
    assert calls == [] and gate.snapshot().occupiedSlots == 0
    gate.resources = lambda: True
    gate.wait_seconds = 0.2
    with sessions.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(ProviderExecutionDisabledError):
        await gate.run(operation, timeout_seconds=1)
    assert calls == []


async def test_failure_and_cancellation_hold_capacity_until_bound(native):
    sessions, _ = native
    now = [datetime.now(UTC)]
    gate = capacity(sessions, clock=lambda: now[0])

    async def operation():
        raise ProviderUnavailableError("fixture failure")

    with pytest.raises(ProviderUnavailableError):
        await gate.run(operation, timeout_seconds=1)
    assert gate.snapshot().occupiedSlots == 1
    now[0] += timedelta(seconds=10)
    started = asyncio.Event()

    async def waiting():
        started.set()
        await asyncio.Event().wait()

    task = asyncio.create_task(gate.run(waiting, timeout_seconds=1))
    await asyncio.wait_for(started.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert gate.snapshot().occupiedSlots == 1
    now[0] += timedelta(seconds=10)
    assert gate.snapshot().occupiedSlots == 0


async def test_capacity_wait_does_not_checkpoint_or_fallback(native):
    sessions, _ = native
    gate = capacity(sessions, wait_seconds=0.05)
    assert gate.try_acquire(1) is not None
    first, second = FakeProvider("first"), FakeProvider("second")
    first.timeout_seconds = second.timeout_seconds = 1
    router = ModelRouter(
        ProviderRegistry([first, second]),
        RetryExecutor(RetryPolicy(maximum_attempts=1)),
        capacity=gate,
    )
    callbacks = []

    async def before(provider, model):
        callbacks.append(provider)

    with pytest.raises(BudgetExceededError):
        await router.execute(
            request=ModelExecutionRequest(prompt="fixture"),
            requirements=RoutingRequirements(
                allow_fallback=True, allow_quota_fallback=True, maximum_fallbacks=1
            ),
            budget=TaskBudget(maximum_requests=2),
            before_dispatch=before,
        )
    assert not callbacks and not first.execute_calls and not second.execute_calls


def test_expired_live_started_owner_cannot_be_replaced(native):
    sessions, _ = native
    now = [datetime.now(UTC)]
    gate = capacity(sessions, clock=lambda: now[0])
    claim = gate.try_acquire(1)
    gate.start(claim, 1)
    now[0] += timedelta(seconds=10)
    assert capacity(sessions, clock=lambda: now[0]).try_acquire(1) is None
    assert gate.snapshot().occupiedSlots == 1
    gate.settle(claim)
    assert gate.try_acquire(1) is not None


async def test_stop_after_wait_before_physical_call_releases_unused_slot(native):
    sessions, _ = native
    gate = capacity(sessions)
    calls = []

    async def before():
        with sessions.begin() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
        raise ProviderExecutionDisabledError("fixture stop")

    async def operation():
        calls.append(True)

    with pytest.raises(ProviderExecutionDisabledError):
        await gate.run(operation, timeout_seconds=1, before_dispatch=before)
    with sessions.begin() as session:
        session.get(SystemStateRow, 1).emergency_stop = False
    assert not calls and gate.snapshot().occupiedSlots == 0


def test_operator_ceiling_defaults_and_development_router_inheritance(native):
    from pydantic import ValidationError

    from app.core.config import Settings
    from app.development_agent.config import DevelopmentProviderSettings, build_development_router
    from app.model_providers.factory import build_model_router

    sessions, _ = native
    settings = Settings(
        _env_file=None,
        JARVIS_MODEL_OLLAMA_ENABLED=True,
        JARVIS_MODEL_EXECUTION_MODE="local_only",
        JARVIS_MODEL_OLLAMA_MODEL="fixture",
        JARVIS_MODEL_OLLAMA_CAPABILITIES="chat,code_generation,structured_output",
    )
    original = build_model_router(settings, sessions)
    assert original.capacity.maximum == 1
    child = build_development_router(
        DevelopmentProviderSettings(enabled=True, provider="local", model="fixture"), original
    )
    assert child.capacity is original.capacity
    with pytest.raises(ValidationError):
        Settings(_env_file=None, JARVIS_MODEL_INFERENCE_MAX_CONCURRENCY=5)


def test_dead_process_reservation_recovers_without_request_replay(native):
    import json
    import subprocess
    import sys

    sessions, url = native
    source = """
import json, sys
from app.db.session import create_database_engine, create_session_factory
from app.model_providers.inference_capacity import InferenceCapacity
engine=create_database_engine(sys.argv[1])
gate=InferenceCapacity(create_session_factory(engine), maximum=1, resources=lambda: True)
claim=gate.try_acquire(1)
gate.start(claim,1)
print(json.dumps(claim),flush=True)
sys.stdin.readline()
engine.dispose()
"""
    child = subprocess.Popen(
        [sys.executable, "-c", source, url],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        claim = json.loads(child.stdout.readline())
        assert claim

        def later():
            return datetime.now(UTC) + timedelta(seconds=10)

        restarted = capacity(sessions, clock=later)
        assert restarted.try_acquire(1) is None
        child.communicate("stop\n", timeout=10)
        assert child.returncode == 0
        assert restarted.try_acquire(1) is not None
    finally:
        if child.poll() is None:
            child.kill()
            child.communicate(timeout=10)


@pytest.mark.parametrize("default,requested,succeeds", [(0.01, 0.2, True), (0.2, 0.01, False)])
async def test_gate_matches_adapter_request_timeout(native, default, requested, succeeds):
    from app.model_providers.errors import RequestTimeoutError

    sessions, _ = native

    class SlowProvider(FakeProvider):
        timeout_seconds = default

        async def execute(self, request):
            await asyncio.sleep(0.04)
            return _response(self.name, request.model)

    gate = capacity(sessions)
    router = ModelRouter(
        ProviderRegistry([SlowProvider("fixture")]),
        RetryExecutor(RetryPolicy(maximum_attempts=1)),
        capacity=gate,
    )

    async def run():
        return await router.execute(
            request=ModelExecutionRequest(prompt="fixture", timeout_seconds=requested),
            requirements=RoutingRequirements(),
            budget=TaskBudget(maximum_requests=1),
        )

    if succeeds:
        assert (await run()).provider == "fixture"
    else:
        with pytest.raises(RequestTimeoutError):
            await run()


async def test_cancelled_acquisition_releases_late_claim(native, monkeypatch):
    from threading import Event

    sessions, _ = native
    gate = InferenceCapacity(sessions, maximum=1, resources=lambda: True, wait_seconds=2)
    entered, proceed, committed = Event(), Event(), Event()
    original = gate.try_acquire
    calls = []

    def paused(seconds, **kwargs):
        entered.set()
        assert proceed.wait(3)
        result = original(seconds, **kwargs)
        committed.set()
        return result

    monkeypatch.setattr(gate, "try_acquire", paused)

    async def operation():
        calls.append(True)

    task = asyncio.create_task(gate.run(operation, timeout_seconds=300))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        proceed.set()
        assert await asyncio.to_thread(committed.wait, 2)
        for _ in range(30):
            if gate.snapshot().occupiedSlots == 0:
                break
            await asyncio.sleep(0.01)
        assert gate.snapshot().occupiedSlots == 0 and not calls
    finally:
        proceed.set()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize("commit_before_timeout", [False, True])
async def test_expired_admission_does_not_hold_unused_capacity(
    native, monkeypatch, commit_before_timeout
):
    from threading import Event

    sessions, _ = native
    wall_clock = datetime.now(UTC)
    gate = capacity(sessions, wait_seconds=0.5, clock=lambda: wall_clock)
    original = gate.try_acquire
    entered, proceed, returned = Event(), Event(), Event()

    def paused(seconds, **kwargs):
        try:
            claim = original(seconds, **kwargs) if commit_before_timeout else None
            if commit_before_timeout:
                assert claim is not None
            entered.set()
            assert proceed.wait(5)
            if not commit_before_timeout:
                assert original(seconds, **kwargs) is None
            return claim
        finally:
            returned.set()

    async def forbidden():
        pytest.fail("An expired admission must never reach model dispatch")

    with monkeypatch.context() as scoped:
        scoped.setattr(gate, "try_acquire", paused)
        task = asyncio.create_task(gate.run(forbidden, timeout_seconds=30))
        try:
            assert await asyncio.to_thread(entered.wait, 3)
            assert gate.snapshot().occupiedSlots == int(commit_before_timeout)
            with pytest.raises(BudgetExceededError):
                await asyncio.wait_for(asyncio.shield(task), 3)
            assert gate.snapshot().occupiedSlots == 0
        finally:
            proceed.set()
            await asyncio.gather(task, return_exceptions=True)
            assert await asyncio.to_thread(returned.wait, 3)

    assert gate.snapshot().occupiedSlots == 0
    assert await gate.run(lambda: asyncio.sleep(0, result="next"), timeout_seconds=1) == "next"


async def test_busy_inference_gate_preserves_real_nonbillable_provider_quota(native):
    import httpx
    from pydantic import SecretStr

    from app.model_providers.free_capacity import FreeCapacityRepository
    from app.model_providers.free_endpoints import compatible_endpoint
    from app.model_providers.openai_compatible import HealthCheckStrategy, OpenAICompatibleProvider
    from tests.test_free_ai_capacity import allowance

    sessions, _ = native
    quota = FreeCapacityRepository(sessions)
    grant = allowance(provider="fixture-free", integration="openrouter", models={"model:free"})
    quota.configure([grant])
    endpoint = compatible_endpoint(grant)
    calls = []

    def unexpected(request):
        calls.append(request)
        raise AssertionError("capacity wait dispatched HTTP")

    async with httpx.AsyncClient(
        base_url=endpoint, transport=httpx.MockTransport(unexpected)
    ) as client:
        provider = OpenAICompatibleProvider(
            name=grant.provider,
            base_url=endpoint,
            api_key=SecretStr("test-key"),
            default_model="model:free",
            execution_mode="free_only",
            health_strategy=HealthCheckStrategy.CONFIGURATION,
            free_allowance=grant,
            free_capacity=quota,
            client=client,
        )
        gate = capacity(sessions, wait_seconds=0.05)
        assert gate.try_acquire(1) is not None
        before = quota.snapshot()
        router = ModelRouter(
            ProviderRegistry([provider]),
            RetryExecutor(RetryPolicy(maximum_attempts=1)),
            capacity=gate,
        )
        with pytest.raises(BudgetExceededError):
            await router.execute(
                request=ModelExecutionRequest(prompt="fixture", max_output_tokens=64),
                requirements=RoutingRequirements(allow_remote=True),
                budget=TaskBudget(maximum_requests=1),
            )
        assert not calls and quota.snapshot() == before


@pytest.mark.parametrize("failure", ["quota", "network", "rejection"])
async def test_native_predispatch_refusal_releases_only_unused_capacity(
    native, monkeypatch, failure
):
    import httpx
    from pydantic import SecretStr

    from app.model_providers.errors import QuotaExhaustedError
    from app.model_providers.free_capacity import FreeCapacityRepository
    from app.model_providers.free_endpoints import compatible_endpoint
    from app.model_providers.openai_compatible import HealthCheckStrategy, OpenAICompatibleProvider
    from tests.test_free_ai_capacity import allowance

    sessions, _ = native
    quota = FreeCapacityRepository(sessions)
    grant = allowance(provider="fixture-free", integration="openrouter", models={"model:free"})
    quota.configure([grant])
    endpoint = compatible_endpoint(grant)
    calls = []

    def transport(request):
        calls.append(True)
        if failure == "network":
            raise httpx.ReadTimeout("ambiguous fixture", request=request)
        return httpx.Response(429, json={"error": {"message": "quota exhausted"}})

    def refuse(*args, **kwargs):
        raise QuotaExhaustedError("native quota refusal before HTTP")

    async with httpx.AsyncClient(
        base_url=endpoint, transport=httpx.MockTransport(transport)
    ) as client:
        provider = OpenAICompatibleProvider(
            name=grant.provider,
            base_url=endpoint,
            api_key=SecretStr("test-key"),
            default_model="model:free",
            execution_mode="free_only",
            health_strategy=HealthCheckStrategy.CONFIGURATION,
            free_allowance=grant,
            free_capacity=quota,
            client=client,
        )
        if failure == "quota":
            monkeypatch.setattr(quota, "reserve", refuse)
        gate = capacity(sessions)
        from app.model_providers.errors import ModelProviderError

        expected = QuotaExhaustedError if failure == "quota" else ModelProviderError
        with pytest.raises(expected):
            await gate.run(
                lambda: provider.execute(
                    ModelExecutionRequest(prompt="fixture", max_output_tokens=64)
                ),
                timeout_seconds=30,
            )
        assert calls == ([] if failure == "quota" else [True])
        assert gate.snapshot().occupiedSlots == (0 if failure == "quota" else 1)
        if failure == "quota":
            assert (
                await gate.run(lambda: asyncio.sleep(0, result="next"), timeout_seconds=30)
                == "next"
            )
            second = FakeProvider("second")
            router = ModelRouter(
                ProviderRegistry([provider, second]),
                RetryExecutor(RetryPolicy(maximum_attempts=1)),
                capacity=gate,
            )
            result = await router.execute(
                request=ModelExecutionRequest(prompt="fixture", max_output_tokens=64),
                requirements=RoutingRequirements(
                    requested_provider=provider.name,
                    allow_remote=True,
                    allow_fallback=True,
                    allow_quota_fallback=True,
                    maximum_fallbacks=1,
                ),
                budget=TaskBudget(maximum_requests=2),
            )
            assert result.provider == "second" and not calls
            assert gate.snapshot().occupiedSlots == 0


async def test_local_native_configuration_refusal_releases_capacity(native):
    from app.model_providers.ollama import OllamaProvider

    sessions, _ = native
    gate = capacity(sessions)
    provider = OllamaProvider(default_model="fixture-cloud", execution_mode="local_only")
    with pytest.raises(ProviderExecutionDisabledError):
        await gate.run(
            lambda: provider.execute(ModelExecutionRequest(prompt="fixture")), timeout_seconds=30
        )
    assert gate.snapshot().occupiedSlots == 0


@pytest.mark.parametrize("cancel", [False, True])
async def test_native_preflight_cancellation_and_timeout_remain_quarantined(
    native, monkeypatch, cancel
):
    import time

    from pydantic import SecretStr

    from app.model_providers.errors import RequestTimeoutError
    from app.model_providers.openai_compatible import OpenAICompatibleProvider

    sessions, _ = native
    gate = InferenceCapacity(sessions, resources=lambda: True, wait_seconds=5)
    acquire = gate.try_acquire

    def delayed_acquisition(seconds, **kwargs):
        # Model realistic SQLite/thread scheduling separately from the short
        # provider deadline. This test must reach preflight before exercising it.
        time.sleep(0.1)
        return acquire(seconds, **kwargs)

    monkeypatch.setattr(gate, "try_acquire", delayed_acquisition)
    provider = OpenAICompatibleProvider(
        name="fixture",
        base_url="http://127.0.0.1:11434/v1",
        api_key=SecretStr("fixture"),
        default_model="fixture",
        execution_mode="local_only",
    )
    entered = asyncio.Event()

    async def preflight(*args):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(provider, "_execute", preflight)
    task = asyncio.create_task(
        gate.run(
            lambda: provider.execute(ModelExecutionRequest(prompt="fixture")),
            timeout_seconds=1 if cancel else 0.02,
        )
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)
        if cancel:
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else RequestTimeoutError):
            await task
    finally:
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert gate.snapshot().occupiedSlots == 1


async def test_minimum_operator_wait_allows_real_cpu_sampling(native):
    import psutil
    from pydantic import ValidationError

    from app.core.config import Settings

    with pytest.raises(ValidationError):
        Settings(_env_file=None, JARVIS_MODEL_INFERENCE_WAIT_SECONDS=0.1)
    settings = Settings(_env_file=None, JARVIS_MODEL_INFERENCE_WAIT_SECONDS=1)
    samples = []

    def measured():
        samples.append(psutil.cpu_percent(interval=0.1))
        return True

    sessions, _ = native
    gate = InferenceCapacity(
        sessions, resources=measured, wait_seconds=settings.model_inference_wait_seconds
    )
    assert await gate.run(lambda: asyncio.sleep(0, result="idle"), timeout_seconds=1) == "idle"
    assert len(samples) == 1 and gate.snapshot().occupiedSlots == 0


async def test_slow_resource_sample_cannot_hold_admission_open(native, monkeypatch):
    from threading import Event

    sessions, _ = native
    entered, finish = Event(), Event()
    calls = []

    def resources():
        entered.set()
        return finish.wait(5)

    def acquire(*args, **kwargs):
        calls.append("acquire")

    async def operation():
        calls.append("dispatch")

    gate = InferenceCapacity(sessions, resources=resources, wait_seconds=0.3)
    monkeypatch.setattr(gate, "try_acquire", acquire)
    task = asyncio.create_task(gate.run(operation, timeout_seconds=1))
    try:
        assert await asyncio.to_thread(entered.wait, 2)
        with pytest.raises(BudgetExceededError) as failure:
            await asyncio.wait_for(asyncio.shield(task), 2)
        assert failure.value.metadata["reason"] == "inference_capacity_busy"
    finally:
        finish.set()
        await asyncio.gather(task, return_exceptions=True)

    assert calls == []
    assert gate.snapshot().occupiedSlots == 0

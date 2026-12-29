"""Native approval/one-dispatch tests; every provider response is intercepted."""

import json
from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
import pytest

from app.core.errors import DomainError
from tests.test_provider_configuration import SECRET, draft

pytest_plugins = ["tests.test_provider_configuration"]


def test_preparation_refuses_source_changed_since_service_initialization(acceptance, monkeypatch):
    import app.provider_configuration.groq_acceptance as implementation
    from app.models.groq_acceptance import PrepareGroqAcceptance

    _, actor, service, view = acceptance
    monkeypatch.setattr(implementation, "policy_digest", lambda: "d" * 64)
    with pytest.raises(DomainError):
        service.prepare(
            actor,
            PrepareGroqAcceptance(
                provider_name="groq", expected_revision=1, account_evidence=view.plan.evidence
            ),
        )


async def test_concurrent_execute_cannot_send_a_second_physical_request(acceptance):
    import asyncio

    _, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)
    entered, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def held(request):
        calls.append(True)
        entered.set()
        await release.wait()
        raise httpx.ReadTimeout("intercepted uncertain outcome")

    async with httpx.AsyncClient(transport=httpx.MockTransport(held)) as client:
        first = asyncio.create_task(service.execute(actor, view.id, view.plan_hash, client=client))
        await asyncio.wait_for(entered.wait(), 5)
        second = await service.execute(actor, view.id, view.plan_hash, client=client)
        assert second.status == "dispatch_started" and calls == [True]
        release.set()
        assert (await first).status == "uncertain"
        assert (
            await service.execute(actor, view.id, view.plan_hash, client=client)
        ).status == "uncertain"
    assert calls == [True]
    history = service.benchmark_history(actor)
    assert len(history) == 1
    assert history[0].status == "uncertain"
    assert history[0].score is None and history[0].measurement is None


async def test_revoked_exact_approval_refuses_before_http(acceptance):
    from app.db.models import AgentPermissionAssignmentRow

    app, actor, service, view = acceptance
    approved = service.approve(actor, view.id, view.plan_hash)
    with app.state.task_leases._write() as session:
        grant = session.get(AgentPermissionAssignmentRow, approved.approval_grant_id)
        grant.revoked_at = datetime.now(UTC)
    calls = []

    def forbidden(request):
        calls.append(True)
        raise AssertionError("Revoked approval reached HTTP")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(DomainError) as rejected:
            await service.execute(actor, view.id, view.plan_hash, client=client)
    assert rejected.value.code == "GROQ_ACCEPTANCE_PERMISSION_DENIED" and not calls


async def test_durable_capacity_reservations_are_atomic_shared_and_do_not_activate(acceptance):
    from concurrent.futures import ThreadPoolExecutor

    from app.model_providers.groq_rate_limits import RateBlocked
    from app.models.ai_capacity import FreeAllowance
    from app.provider_configuration.groq_capacity import GroqCapacityStore

    app, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)

    def response(request):
        return httpx.Response(
            200,
            headers={
                "x-ratelimit-limit-requests": "1000",
                "x-ratelimit-remaining-requests": "999",
                "x-ratelimit-reset-requests": "1m",
                "x-ratelimit-limit-tokens": "8000",
                "x-ratelimit-remaining-tokens": "7980",
                "x-ratelimit-reset-tokens": "1s",
            },
            json={
                "model": "vendor/model",
                "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        result = await service.execute(actor, view.id, view.plan_hash, client=client)
    assert result.initialized_capacity
    history = service.benchmark_history(actor)
    assert len(history) == 1
    path = "/api/model-configuration/benchmarks/groq-smoke"
    async with httpx.AsyncClient(
        base_url="http://testserver",
        transport=httpx.ASGITransport(app=app, client=("testclient", 50000)),
    ) as dashboard:
        headers = {"Origin": app.state.settings.web_origin}
        denied = await dashboard.get(path, headers=headers)
        report_response = await dashboard.get(
            path, headers={**headers, "X-Jarvis-Actor-Id": actor.actor_id}
        )
    assert denied.status_code == 403
    assert report_response.status_code == 200
    assert report_response.headers["Cache-Control"] == "no-store"
    report = report_response.json()["data"][0]
    assert report == history[0].model_dump(mode="json")
    assert report["score"] == 1
    assert report["dataset_version"] == "groq-smoke/1"
    assert report["plan_hash"] == view.plan_hash
    assert report["measurement"]["response"] == {"ok": True}
    assert report["measurement"]["latency_ms"] >= 0
    assert report["measurement"]["input_tokens"] == 10
    assert report["measurement"]["output_tokens"] == 10
    exported = json.dumps(report)
    for private in (
        SECRET,
        view.plan.evidence.credential_fingerprint,
        view.plan.evidence.account_id,
    ):
        assert private not in exported

    now = datetime.now(UTC)
    grant = FreeAllowance(
        provider="groq",
        integration="groq",
        account_id="fixture-account",
        shared_bucket="fixture",
        models={"vendor/model"},
        credential_env="FIXTURE_GROQ_KEY",
        credential_fingerprint=view.plan.evidence.credential_fingerprint,
        evidence_reference="fixture://response-headers",
        verified_at=now,
        valid_until=now + timedelta(minutes=1),
        window_start=now,
        resets_at=now + timedelta(minutes=1),
        remaining_requests=999,
        nonbillable=True,
        billing_enabled=False,
        automatic_recharge=False,
        credit_consumption=False,
    )

    expired_window = grant.model_copy(
        update={
            "window_start": now - timedelta(minutes=2),
            "verified_at": now - timedelta(minutes=2),
            "resets_at": now - timedelta(seconds=1),
        }
    )
    store = GroqCapacityStore(app)
    account_only = FreeAllowance.model_validate(
        grant.model_dump(exclude={"window_start", "resets_at", "remaining_requests"})
    )
    assert store.available(account_only, "vendor/model", 1)
    from copy import deepcopy

    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    scope = rate_scope(grant.account_id, "vendor/model")
    with store.repository.sessions() as session:
        row = session.get(GroqRateStateRow, scope)
        before_rate = {
            name: deepcopy(getattr(row, name))
            for name in ("payload", "revision", "private_digest", "last_audit_id")
        }
    assert store.available(expired_window, "vendor/model", 1)
    assert not store.available(
        grant.model_copy(update={"valid_until": now - timedelta(seconds=1)}), "vendor/model", 1
    )
    assert not store.available(
        grant.model_copy(update={"billing_enabled": True}), "vendor/model", 1
    )
    from pydantic import SecretStr

    from app.model_providers.contracts import ModelExecutionRequest
    from app.model_providers.openai_compatible import OpenAICompatibleProvider

    async with httpx.AsyncClient(
        base_url="https://api.groq.com/openai/v1/", transport=httpx.MockTransport(response)
    ) as client:
        adapter = OpenAICompatibleProvider(
            name="groq",
            base_url=str(client.base_url),
            api_key=SecretStr(SECRET),
            default_model="vendor/model",
            execution_mode="free_only",
            free_allowance=grant,
            groq_capacity=store,
            client=client,
        )
        ordinary = await adapter.execute(ModelExecutionRequest(prompt="ordinary"))
    assert ordinary.total_tokens == 20

    def reserve_one(index):
        store = GroqCapacityStore(app)
        alias = grant.model_copy(
            update={"provider": f"groq_{index}", "shared_bucket": f"alias_{index}"}
        )
        try:
            return store.reserve(alias, "vendor/model", f"dispatch-{index}", 2000)
        except RateBlocked:
            return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        permits = list(pool.map(reserve_one, range(8)))
    assert sum(permit is not None for permit in permits) == 3
    store = GroqCapacityStore(app)
    assert not store.available(grant, "vendor/model", 2000)
    from app.model_providers.errors import ProviderExecutionDisabledError

    live = [True]
    reserve_before_revocation = store.reserve

    def revoke_during_reservation(*args):
        permit = reserve_before_revocation(*args)
        live[0] = False
        return permit

    store.reserve = revoke_during_reservation
    escaped = []

    def forbidden(request):
        escaped.append(True)
        raise AssertionError("A revoked profile reached physical HTTP")

    async with httpx.AsyncClient(
        base_url="https://api.groq.com/openai/v1/", transport=httpx.MockTransport(forbidden)
    ) as client:
        adapter = OpenAICompatibleProvider(
            name="groq",
            base_url=str(client.base_url),
            api_key=SecretStr(SECRET),
            default_model="vendor/model",
            execution_mode="free_only",
            free_allowance=grant,
            groq_capacity=store,
            client=client,
            configuration_guard=lambda: live[0],
        )
        with pytest.raises(ProviderExecutionDisabledError):
            await adapter.execute(ModelExecutionRequest(prompt="revocation", max_output_tokens=64))
    assert not escaped
    with app.state.task_leases._write() as session:
        row = session.get(GroqRateStateRow, scope)
        for name, value in before_rate.items():
            setattr(row, name, value)
    assert not GroqCapacityStore(app).available(grant, "vendor/model", 1)
    assert not app.state.settings.verified_cloud_execution_allowed
    assert not app.state.provider_configuration_service.list(actor)[0].enabled


def test_http_approval_requires_local_origin_and_exact_confirmation(acceptance):
    from fastapi.testclient import TestClient

    app, actor, _, view = acceptance
    path = f"/api/model-configuration/groq/acceptance/{view.id}/approve"
    headers = {"Origin": app.state.settings.web_origin, "X-Jarvis-Actor-Id": actor.actor_id}
    body = {
        "expected_plan_hash": view.plan_hash,
        "confirmation": "approve_exactly_one_groq_request",
    }
    with TestClient(app, raise_server_exceptions=False) as client:
        assert (
            client.post(
                path, json=body, headers={**headers, "Forwarded": "for=127.0.0.1"}
            ).status_code
            == 403
        )
        assert (
            client.post(
                path, json={"expected_plan_hash": view.plan_hash}, headers=headers
            ).status_code
            == 422
        )
        response = client.post(path, json=body, headers=headers)
    assert response.status_code == 200
    assert response.json()["data"]["status"] == "approved"
    assert not app.state.settings.verified_cloud_execution_allowed


@pytest.mark.parametrize("content,completion", [('{"ok":1}', 10), ('{"ok":true}', 513)])
async def test_invalid_success_cannot_initialize_capacity(acceptance, content, completion):
    _, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)

    def response(request):
        return httpx.Response(
            200,
            headers={
                "x-ratelimit-limit-requests": "1000",
                "x-ratelimit-remaining-requests": "999",
                "x-ratelimit-reset-requests": "1m",
                "x-ratelimit-limit-tokens": "8000",
                "x-ratelimit-remaining-tokens": "7000",
                "x-ratelimit-reset-tokens": "1s",
            },
            json={
                "model": "vendor/model",
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": completion,
                    "total_tokens": 10 + completion,
                },
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        result = await service.execute(actor, view.id, view.plan_hash, client=client)
    assert result.status == "failed" and not result.initialized_capacity
    assert result.result_code == "provider_response_invalid"


@pytest.fixture
def acceptance(profile_app, monkeypatch):
    import os

    if os.name != "nt":
        from pydantic import SecretStr

        monkeypatch.setattr(
            "app.provider_configuration.service.protect",
            lambda key: b"opaque:" + key.get_secret_value().encode(),
        )
        monkeypatch.setattr(
            "app.provider_configuration.service.unprotect",
            lambda payload: SecretStr(payload.removeprefix(b"opaque:").decode()),
        )
    from app.models.groq_acceptance import GroqAccountEvidence, PrepareGroqAcceptance
    from app.provider_configuration.bootstrap import ProviderRuntimeControls
    from app.provider_configuration.groq_acceptance import GroqAcceptanceService

    app, actor = profile_app
    app.state.provider_runtime_controls = ProviderRuntimeControls(
        JARVIS_MODEL_EXECUTION_MODE="free_only", JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True
    )
    app.state.provider_configuration_service.save(actor, draft())
    now = datetime.now(UTC)
    evidence = GroqAccountEvidence(
        account_id="fixture-account",
        model="vendor/model",
        credential_fingerprint=sha256(SECRET.encode()).hexdigest(),
        plan="Free",
        nonbillable=True,
        billing_enabled=False,
        credit_consumption=False,
        automatic_recharge=False,
        limits={"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000},
        verified_at=now,
        valid_until=now + timedelta(minutes=10),
        evidence_references=["fixture://independent-console-proof"],
        evidence_digest="a" * 64,
        account_key_association_confirmed=True,
    )
    service = GroqAcceptanceService(app)
    view = service.prepare(
        actor,
        PrepareGroqAcceptance(provider_name="groq", expected_revision=1, account_evidence=evidence),
    )
    return app, actor, service, view


async def test_preparation_never_grants_inference_or_normal_activation(acceptance):
    app, actor, service, view = acceptance
    assert view.status == "prepared" and view.plan.maximum_requests == 1
    assert not app.state.settings.verified_cloud_execution_allowed
    assert not app.state.provider_configuration_service.list(actor)[0].enabled
    with pytest.raises(DomainError) as rejected:
        await service.execute(actor, view.id, view.plan_hash)
    assert rejected.value.code == "GROQ_ACCEPTANCE_APPROVAL_REQUIRED"


async def test_approved_request_runs_once_captures_headers_and_never_activates(acceptance):
    app, actor, service, view = acceptance
    approved = service.approve(actor, view.id, view.plan_hash)
    assert approved.status == "approved"
    calls = []

    def response(request):
        assert request.method == "POST" and str(request.url) == view.plan.endpoint
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        body = json.loads(request.content)
        assert body == view.plan.request_body and "tools" not in body
        calls.append(True)
        return httpx.Response(
            200,
            headers={
                "x-ratelimit-limit-requests": "1000",
                "x-ratelimit-remaining-requests": "999",
                "x-ratelimit-reset-requests": "1m26.4s",
                "x-ratelimit-limit-tokens": "8000",
                "x-ratelimit-remaining-tokens": "7980",
                "x-ratelimit-reset-tokens": "1s",
            },
            json={
                "model": "vendor/model",
                "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(response)) as client:
        result = await service.execute(actor, view.id, view.plan_hash, client=client)
        replay = await service.execute(actor, view.id, view.plan_hash, client=client)
    assert result == replay and result.status == "succeeded" and result.initialized_capacity
    assert result.quota_observation.rpd_remaining == 999
    assert result.quota_observation.tpm_remaining == 7980
    assert calls == [True]
    assert not app.state.settings.verified_cloud_execution_allowed
    assert not app.state.provider_configuration_service.list(actor)[0].enabled
    assert SECRET not in result.model_dump_json()


async def test_uncertain_outcome_cannot_be_replayed(acceptance):
    _, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)
    calls = []

    def timeout(request):
        calls.append(True)
        raise httpx.ReadTimeout("untrusted detail must not escape", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        first = await service.execute(actor, view.id, view.plan_hash, client=client)
        second = await service.execute(actor, view.id, view.plan_hash, client=client)
    assert first == second and first.status == "uncertain" and calls == [True]


async def test_profile_change_revokes_approved_request_before_network(acceptance):
    app, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)
    app.state.provider_configuration_service.save(
        actor, draft(expected_revision=1, api_key=None, priority=10)
    )
    with pytest.raises(DomainError) as rejected:
        await service.execute(actor, view.id, view.plan_hash)
    assert rejected.value.code == "GROQ_ACCEPTANCE_BINDING_CHANGED"


@pytest.mark.parametrize("gate", ["execution_mode", "cloud_enabled"])
async def test_approved_groq_acceptance_requires_host_activation_before_dispatch(acceptance, gate):
    app, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)
    setattr(
        app.state.provider_runtime_controls, gate, "disabled" if gate == "execution_mode" else False
    )

    def forbidden(_):
        pytest.fail("Host-disabled Groq acceptance reached the network")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(DomainError) as error:
            await service.execute(actor, view.id, view.plan_hash, client=client)
    assert error.value.code == "GROQ_ACCEPTANCE_DISABLED"
    assert service.get(actor, view.id).status == "approved"


def _acceptance_response(request):
    return httpx.Response(
        200,
        headers={
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-remaining-requests": "999",
            "x-ratelimit-reset-requests": "1m",
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-remaining-tokens": "7980",
            "x-ratelimit-reset-tokens": "1s",
        },
        json={
            "model": "vendor/model",
            "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
        },
    )


async def _succeed(service, actor, view):
    service.approve(actor, view.id, view.plan_hash)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_acceptance_response)) as client:
        result = await service.execute(actor, view.id, view.plan_hash, client=client)
    assert result.status == "succeeded" and result.initialized_capacity
    return result


def _prepare_again(service, actor, view):
    from app.models.groq_acceptance import PrepareGroqAcceptance

    return service.prepare(
        actor,
        PrepareGroqAcceptance(
            provider_name="groq",
            expected_revision=1,
            account_evidence=view.plan.evidence,
        ),
    )


async def test_current_success_is_suppressed_until_the_receipt_expires(acceptance, monkeypatch):
    from datetime import timedelta

    _, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    replay = _prepare_again(service, actor, view)
    assert replay.id == succeeded.id and replay.status == "succeeded"
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    renewed = _prepare_again(service, actor, view)
    assert renewed.status == "prepared" and renewed.id == succeeded.id
    assert renewed.plan_hash != succeeded.plan_hash
    assert renewed.plan.profile_revision == succeeded.plan.profile_revision
    assert (
        renewed.plan.evidence.credential_fingerprint
        == succeeded.plan.evidence.credential_fingerprint
    )


async def test_renewal_preserves_the_rate_ledger_and_pending_reservations(acceptance, monkeypatch):
    from datetime import timedelta

    from app.models.ai_capacity import FreeAllowance
    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_capacity import GroqCapacityStore
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        before = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    monkeypatch.setattr("app.identity.service.now", lambda: later)
    monkeypatch.setattr(GroqCapacityStore, "reserve", GroqCapacityStore.reserve)
    grant = FreeAllowance(
        provider="groq",
        integration="groq",
        account_id=view.plan.evidence.account_id,
        shared_bucket="fixture",
        models={"vendor/model"},
        credential_env="FIXTURE_GROQ_KEY",
        credential_fingerprint=view.plan.evidence.credential_fingerprint,
        evidence_reference="fixture://response-headers",
        verified_at=later,
        valid_until=later + timedelta(minutes=5),
        window_start=later,
        resets_at=later + timedelta(minutes=5),
        remaining_requests=999,
        nonbillable=True,
        billing_enabled=False,
        automatic_recharge=False,
        credit_consumption=False,
    )
    # Evidence on the original receipt is still the acceptance binding; the store
    # only needs a current nonbillable grant to place a pending reservation.
    store = GroqCapacityStore(app)
    monkeypatch.setattr(store.repository, "now", lambda: later)
    store.reserve(grant, "vendor/model", "pending-fixture", 100)
    renewed = _prepare_again(service, actor, view)
    service.approve(actor, renewed.id, renewed.plan_hash)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_acceptance_response)) as client:
        result = await service.execute(actor, renewed.id, renewed.plan_hash, client=client)
    assert result.status == "succeeded"
    with service.repository.sessions() as session:
        after = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
        rate_row = session.get(GroqRateStateRow, scope)
    assert rate_row.acceptance_id == renewed.id
    assert set(before.reservations) <= set(after.reservations)
    assert after.reservations["pending-fixture"].status == "reserved"
    assert renewed.plan_hash in after.reservations
    assert after.remote_tpm_remaining < before.remote_tpm_remaining


async def test_renewal_refuses_when_pending_reservations_exhaust_capacity(acceptance, monkeypatch):
    from datetime import timedelta

    from app.models.ai_capacity import FreeAllowance
    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_capacity import GroqCapacityStore
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    monkeypatch.setattr("app.identity.service.now", lambda: later)
    grant = FreeAllowance(
        provider="groq",
        integration="groq",
        account_id=view.plan.evidence.account_id,
        shared_bucket="fixture",
        models={"vendor/model"},
        credential_env="FIXTURE_GROQ_KEY",
        credential_fingerprint=view.plan.evidence.credential_fingerprint,
        evidence_reference="fixture://response-headers",
        verified_at=later,
        valid_until=later + timedelta(minutes=5),
        window_start=later,
        resets_at=later + timedelta(minutes=5),
        remaining_requests=999,
        nonbillable=True,
        billing_enabled=False,
        automatic_recharge=False,
        credit_consumption=False,
    )
    store = GroqCapacityStore(app)
    monkeypatch.setattr(store.repository, "now", lambda: later)
    store.reserve(grant, "vendor/model", "pending-exhaust", 7980)
    renewed = _prepare_again(service, actor, view)
    service.approve(actor, renewed.id, renewed.plan_hash)
    calls = []

    def forbidden(request):
        calls.append(request)
        raise AssertionError("Quota-exhausted renewal reached the network")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:
        with pytest.raises(DomainError) as rejected:
            await service.execute(actor, renewed.id, renewed.plan_hash, client=client)
    assert rejected.value.code == "GROQ_ACCEPTANCE_QUOTA" and not calls
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        state = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert state.reservations["pending-exhaust"].status == "reserved"
    assert service.get(actor, renewed.id).status == "approved"


async def test_ambiguous_acceptance_cannot_be_renewed(acceptance, monkeypatch):
    from datetime import timedelta

    _, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)

    def timeout(request):
        raise httpx.ReadTimeout("untrusted detail must not escape", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(timeout)) as client:
        uncertain = await service.execute(actor, view.id, view.plan_hash, client=client)
    assert uncertain.status == "uncertain"
    monkeypatch.setattr(
        service.repository, "now", lambda: uncertain.plan.expires_at + timedelta(seconds=1)
    )
    retained = _prepare_again(service, actor, view)
    assert retained.id == uncertain.id and retained.status == "uncertain"


async def test_renewal_requires_the_current_profile_and_credential(acceptance, monkeypatch):
    from datetime import timedelta

    from app.models.groq_acceptance import PrepareGroqAcceptance

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    with pytest.raises(DomainError):
        service.prepare(
            actor,
            PrepareGroqAcceptance(
                provider_name="groq",
                expected_revision=2,
                account_evidence=view.plan.evidence,
            ),
        )
    changed = view.plan.evidence.model_copy(update={"credential_fingerprint": "b" * 64})
    with pytest.raises(DomainError) as rejected:
        service.prepare(
            actor,
            PrepareGroqAcceptance(
                provider_name="groq", expected_revision=1, account_evidence=changed
            ),
        )
    assert rejected.value.code == "GROQ_ACCEPTANCE_BINDING_CHANGED"
    retained = service.get(actor, succeeded.id)
    assert retained.status == "succeeded"


async def test_renewal_binds_the_newly_issued_unexpired_approval_grant(acceptance, monkeypatch):
    from datetime import timedelta

    import app.identity.service as identity_clock
    from app.db.models import AgentPermissionAssignmentRow

    app, actor, service, view = acceptance
    service.approve(actor, view.id, view.plan_hash)
    original = service.get(actor, view.id)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_acceptance_response)) as client:
        succeeded = await service.execute(actor, view.id, view.plan_hash, client=client)
    assert succeeded.status == "succeeded"
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    monkeypatch.setattr(identity_clock, "now", lambda: later)
    renewed = _prepare_again(service, actor, view)
    approved = service.approve(actor, renewed.id, renewed.plan_hash)
    assert approved.approval_grant_id != original.approval_grant_id
    with app.state.repository.session_factory() as session:
        grant = session.get(AgentPermissionAssignmentRow, approved.approval_grant_id)
        expired = session.get(AgentPermissionAssignmentRow, original.approval_grant_id)
    assert grant is not None
    grant_expiry = (
        grant.expires_at
        if grant.expires_at.tzinfo
        else grant.expires_at.replace(tzinfo=later.tzinfo)
    )
    expired_at = (
        expired.expires_at
        if expired.expires_at.tzinfo
        else expired.expires_at.replace(tzinfo=later.tzinfo)
    )
    assert grant_expiry == renewed.plan.expires_at
    assert expired is not None and expired_at <= later
    async with httpx.AsyncClient(transport=httpx.MockTransport(_acceptance_response)) as client:
        result = await service.execute(actor, renewed.id, renewed.plan_hash, client=client)
    assert result.status == "succeeded" and result.initialized_capacity


async def test_renewal_applies_elapsed_tpm_reset_without_clearing_pending_reservations(
    acceptance, monkeypatch
):
    from datetime import timedelta

    from app.models.ai_capacity import FreeAllowance
    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_capacity import GroqCapacityStore
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    monkeypatch.setattr("app.identity.service.now", lambda: later)
    grant = FreeAllowance(
        provider="groq",
        integration="groq",
        account_id=view.plan.evidence.account_id,
        shared_bucket="fixture",
        models={"vendor/model"},
        credential_env="FIXTURE_GROQ_KEY",
        credential_fingerprint=view.plan.evidence.credential_fingerprint,
        evidence_reference="fixture://response-headers",
        verified_at=later,
        valid_until=later + timedelta(minutes=5),
        window_start=later,
        resets_at=later + timedelta(minutes=5),
        remaining_requests=999,
        nonbillable=True,
        billing_enabled=False,
        automatic_recharge=False,
        credit_consumption=False,
    )
    store = GroqCapacityStore(app)
    monkeypatch.setattr(store.repository, "now", lambda: later)
    store.reserve(grant, "vendor/model", "pending-reset", 100)
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with app.state.task_leases._write() as session:
        row, state = service.repository.rate(session, scope)
        exhausted = state.model_copy(
            update={
                "remote_tpm_remaining": 500,
                "remote_tpm_reset": later - timedelta(seconds=1),
            }
        )
        service.repository.write(session, row, exhausted, "rate", actor.actor_id)
    renewed = _prepare_again(service, actor, view)
    service.approve(actor, renewed.id, renewed.plan_hash)
    async with httpx.AsyncClient(transport=httpx.MockTransport(_acceptance_response)) as client:
        result = await service.execute(actor, renewed.id, renewed.plan_hash, client=client)
    assert result.status == "succeeded"
    with service.repository.sessions() as session:
        after = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert after.reservations["pending-reset"].status == "reserved"
    assert succeeded.id in after.reservations
    assert renewed.plan_hash in after.reservations
    assert after.remote_tpm_limit is not None


def _renewal_grant(view, later):
    from app.models.ai_capacity import FreeAllowance

    return FreeAllowance(
        provider="groq",
        integration="groq",
        account_id=view.plan.evidence.account_id,
        shared_bucket="fixture",
        models={"vendor/model"},
        credential_env="FIXTURE_GROQ_KEY",
        credential_fingerprint=view.plan.evidence.credential_fingerprint,
        evidence_reference="fixture://response-headers",
        verified_at=later,
        valid_until=later + timedelta(minutes=5),
        window_start=later,
        resets_at=later + timedelta(minutes=5),
        remaining_requests=999,
        nonbillable=True,
        billing_enabled=False,
        automatic_recharge=False,
        credit_consumption=False,
    )


async def test_in_flight_reservation_settles_while_renewal_is_prepared(acceptance, monkeypatch):
    from app.model_providers.groq_rate_limits import RateBlocked
    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_capacity import GroqCapacityStore
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    monkeypatch.setattr("app.identity.service.now", lambda: later)
    grant = _renewal_grant(view, later)
    store = GroqCapacityStore(app)
    monkeypatch.setattr(store.repository, "now", lambda: later)
    store.reserve(grant, "vendor/model", "inflight-complete", 100)
    store.reserve(grant, "vendor/model", "inflight-reject", 100)
    store.reserve(grant, "vendor/model", "inflight-uncertain", 100)
    renewed = _prepare_again(service, actor, view)
    assert renewed.status == "prepared"
    with pytest.raises(RateBlocked) as blocked:
        store.reserve(grant, "vendor/model", "blocked-during-renewal", 100)
    assert blocked.value.dimensions == ("acceptance_required",)
    headers = {
        "x-ratelimit-limit-requests": "1000",
        "x-ratelimit-remaining-requests": "990",
        "x-ratelimit-reset-requests": "1m",
        "x-ratelimit-limit-tokens": "8000",
        "x-ratelimit-remaining-tokens": "7800",
        "x-ratelimit-reset-tokens": "1s",
    }
    store.complete(grant, "vendor/model", "inflight-complete", 20, headers)
    store.rejected(grant, "vendor/model", "inflight-reject", {"retry-after": "1"})
    store.uncertain(grant, "vendor/model", "inflight-uncertain")
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        state = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert state.reservations["inflight-complete"].status == "completed"
    assert state.reservations["inflight-reject"].status == "rejected"
    assert state.reservations["inflight-uncertain"].status == "uncertain"
    assert service.get(actor, renewed.id).status == "prepared"


async def test_renewal_applies_updated_account_limits_to_the_retained_ledger(
    acceptance, monkeypatch
):
    from app.model_providers.groq_rate_limits import RateBlocked
    from app.models.groq_acceptance import PrepareGroqAcceptance
    from app.models.groq_capacity import GroqLimits, GroqRateState
    from app.provider_configuration.groq_capacity import GroqCapacityStore
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    monkeypatch.setattr("app.identity.service.now", lambda: later)
    grant = _renewal_grant(view, later)
    store = GroqCapacityStore(app)
    monkeypatch.setattr(store.repository, "now", lambda: later)
    store.reserve(grant, "vendor/model", "pending-limits", 100)
    renewed_limits = GroqLimits(rpm=2, rpd=500, tpm=8000, tpd=100000)
    evidence = view.plan.evidence.model_copy(
        update={
            "limits": renewed_limits,
            "verified_at": later,
            "valid_until": later + timedelta(minutes=5),
        }
    )
    renewed = service.prepare(
        actor,
        PrepareGroqAcceptance(provider_name="groq", expected_revision=1, account_evidence=evidence),
    )
    service.approve(actor, renewed.id, renewed.plan_hash)

    def renewed_response(request):
        return httpx.Response(
            200,
            headers={
                "x-ratelimit-limit-requests": "1000",
                "x-ratelimit-remaining-requests": "998",
                "x-ratelimit-reset-requests": "1m",
                "x-ratelimit-limit-tokens": "8000",
                "x-ratelimit-remaining-tokens": "7980",
                "x-ratelimit-reset-tokens": "1s",
            },
            json={
                "model": "vendor/model",
                "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(renewed_response)) as client:
        result = await service.execute(actor, renewed.id, renewed.plan_hash, client=client)
    assert result.status == "succeeded"
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        after = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert after.limits == renewed_limits
    assert after.reservations["pending-limits"].status == "reserved"
    assert succeeded.id in after.reservations
    assert renewed.plan_hash in after.reservations
    assert after.remote_tpm_limit == 8000
    assert after.remote_rpd_limit == 500
    with pytest.raises(RateBlocked) as blocked:
        store.reserve(grant, "vendor/model", "over-renewed-rpm", 100)
    assert "rpm" in blocked.value.dimensions


async def test_renewal_keeps_settlements_made_while_dispatch_is_started(acceptance, monkeypatch):
    import asyncio

    from app.model_providers.groq_rate_limits import RateBlocked
    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_capacity import GroqCapacityStore
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    later = succeeded.plan.expires_at + timedelta(seconds=1)
    monkeypatch.setattr(service.repository, "now", lambda: later)
    monkeypatch.setattr("app.identity.service.now", lambda: later)
    grant = _renewal_grant(view, later)
    store = GroqCapacityStore(app)
    monkeypatch.setattr(store.repository, "now", lambda: later)
    store.reserve(grant, "vendor/model", "inflight-complete", 100)
    store.reserve(grant, "vendor/model", "inflight-reject", 100)
    store.reserve(grant, "vendor/model", "inflight-uncertain", 100)
    store.reserve(grant, "vendor/model", "inflight-cooldown", 100)
    renewed = _prepare_again(service, actor, view)
    service.approve(actor, renewed.id, renewed.plan_hash)
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(request):
        entered.set()
        await release.wait()
        return _acceptance_response(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(held)) as client:
        pending = asyncio.create_task(
            service.execute(actor, renewed.id, renewed.plan_hash, client=client)
        )
        await asyncio.wait_for(entered.wait(), 5)
        assert service.get(actor, renewed.id).status == "dispatch_started"
        with pytest.raises(RateBlocked) as blocked:
            store.reserve(grant, "vendor/model", "blocked-during-dispatch", 100)
        assert blocked.value.dimensions == ("acceptance_required",)
        headers = {
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-remaining-requests": "990",
            "x-ratelimit-reset-requests": "1m",
            "x-ratelimit-limit-tokens": "8000",
            "x-ratelimit-remaining-tokens": "7800",
            "x-ratelimit-reset-tokens": "1s",
        }
        store.complete(grant, "vendor/model", "inflight-complete", 20, headers)
        store.rejected(grant, "vendor/model", "inflight-reject", {})
        store.uncertain(grant, "vendor/model", "inflight-uncertain")
        store.rejected(grant, "vendor/model", "inflight-cooldown", {"retry-after": "30"})
        release.set()
        result = await pending
    assert result.status == "succeeded"
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        after = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert after.reservations["inflight-complete"].status == "completed"
    assert after.reservations["inflight-reject"].status == "rejected"
    assert after.reservations["inflight-uncertain"].status == "uncertain"
    assert after.reservations["inflight-cooldown"].status == "rejected"
    assert after.reservations[renewed.plan_hash].status == "completed"
    assert after.unknown_provider_capacity
    assert after.blocked_until == later + timedelta(seconds=30)
    assert not result.initialized_capacity


class _Clock:
    def __init__(self, current):
        self.current = current

    def __call__(self):
        return self.current

    def advance(self, seconds):
        self.current = self.current + timedelta(seconds=seconds)


async def _renewal_ready(acceptance, monkeypatch):
    from app.provider_configuration.groq_capacity import GroqCapacityStore

    app, actor, service, view = acceptance
    succeeded = await _succeed(service, actor, view)
    clock = _Clock(succeeded.plan.expires_at + timedelta(seconds=1))
    monkeypatch.setattr(service.repository, "now", clock)
    monkeypatch.setattr("app.identity.service.now", clock)
    grant = _renewal_grant(view, clock.current)
    store = GroqCapacityStore(app)
    monkeypatch.setattr(store.repository, "now", clock)
    store.reserve(grant, "vendor/model", "inflight-ordinary", 100)
    renewed = _prepare_again(service, actor, view)
    service.approve(actor, renewed.id, renewed.plan_hash)
    return app, actor, service, view, clock, grant, store, renewed


async def test_renewal_429_settles_after_a_later_ordinary_settlement(acceptance, monkeypatch):
    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view, clock, grant, store, renewed = await _renewal_ready(
        acceptance, monkeypatch
    )
    observed = clock.current

    class Body(httpx.AsyncByteStream):
        async def __aiter__(self):
            clock.advance(2)
            store.complete(
                grant,
                "vendor/model",
                "inflight-ordinary",
                20,
                {
                    "x-ratelimit-limit-requests": "1000",
                    "x-ratelimit-remaining-requests": "990",
                    "x-ratelimit-reset-requests": "1m",
                    "x-ratelimit-limit-tokens": "8000",
                    "x-ratelimit-remaining-tokens": "7800",
                    "x-ratelimit-reset-tokens": "1s",
                },
            )
            yield b""

    def limited(request):
        return httpx.Response(429, headers={"retry-after": "30"}, stream=Body())

    async with httpx.AsyncClient(transport=httpx.MockTransport(limited)) as client:
        result = await service.execute(actor, renewed.id, renewed.plan_hash, client=client)
    assert result.status == "failed" and result.result_code == "provider_429"
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        after = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert after.reservations["inflight-ordinary"].status == "completed"
    assert after.reservations[renewed.plan_hash].status == "rejected"
    assert after.blocked_until == observed + timedelta(seconds=30)
    assert after.last_seen == observed + timedelta(seconds=2)


async def test_renewal_uncertain_keeps_a_later_ordinary_settlement(acceptance, monkeypatch):
    import asyncio

    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view, clock, grant, store, renewed = await _renewal_ready(
        acceptance, monkeypatch
    )
    entered, release = asyncio.Event(), asyncio.Event()

    async def held(request):
        entered.set()
        await release.wait()
        raise httpx.ReadTimeout("intercepted uncertain outcome", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(held)) as client:
        pending = asyncio.create_task(
            service.execute(actor, renewed.id, renewed.plan_hash, client=client)
        )
        await asyncio.wait_for(entered.wait(), 5)
        clock.advance(2)
        store.uncertain(grant, "vendor/model", "inflight-ordinary")
        release.set()
        result = await pending
    assert result.status == "uncertain"
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        after = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert after.reservations["inflight-ordinary"].status == "uncertain"
    assert after.reservations[renewed.plan_hash].status == "uncertain"
    assert after.unknown_provider_capacity
    assert after.last_seen == clock.current


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["total", "zero_input", "zero_output"])
async def test_conflicting_chat_usage_holds_durable_capacity_without_another_send(acceptance, bad):
    from pydantic import SecretStr

    from app.model_providers.contracts import ModelExecutionRequest
    from app.model_providers.errors import MalformedProviderResponseError
    from app.model_providers.openai_compatible import OpenAICompatibleProvider
    from app.models.groq_capacity import GroqRateState
    from app.provider_configuration.groq_capacity import GroqCapacityStore
    from app.provider_configuration.groq_repository import GroqRateStateRow, rate_scope

    app, actor, service, view = acceptance
    await _succeed(service, actor, view)
    grant = _renewal_grant(view, datetime.now(UTC))
    calls = []

    def ambiguous(request):
        calls.append(request)
        result = _acceptance_response(request)
        body = result.json()
        if bad == "total":
            body["usage"]["total_tokens"] = 1
        else:
            body["usage"]["prompt_tokens" if bad == "zero_input" else "completion_tokens"] = 0
            body["usage"]["total_tokens"] = 10
        return httpx.Response(
            200,
            json=body,
            headers={key: value for key, value in result.headers.items() if key.startswith("x-")},
        )

    async with httpx.AsyncClient(
        base_url="https://api.groq.com/openai/v1/", transport=httpx.MockTransport(ambiguous)
    ) as client:
        adapter = OpenAICompatibleProvider(
            name="groq",
            base_url=str(client.base_url),
            api_key=SecretStr(SECRET),
            default_model="vendor/model",
            execution_mode="free_only",
            free_allowance=grant,
            groq_capacity=GroqCapacityStore(app),
            client=client,
        )
        with pytest.raises(MalformedProviderResponseError):
            await adapter.execute(ModelExecutionRequest(prompt="ordinary"))
    scope = rate_scope(view.plan.evidence.account_id, view.plan.evidence.model)
    with service.repository.sessions() as session:
        after = GroqRateState.model_validate(session.get(GroqRateStateRow, scope).payload)
    assert after.unknown_provider_capacity
    assert len([item for item in after.reservations.values() if item.status == "uncertain"]) == 1
    assert not GroqCapacityStore(app).available(grant, "vendor/model", 1)
    assert len(calls) == 1

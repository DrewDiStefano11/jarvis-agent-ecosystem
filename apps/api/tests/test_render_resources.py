"""Hosted ingress regression checks. All provider network calls are blocked."""

import asyncio
import json
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from importlib.util import find_spec
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from app.core.config import Settings
from app.core.errors import DomainError
from app.main import create_app
from app.models.identity import AssignPermissionRequest, CreateAgentRequest
from app.models.provider_configuration import HostedIntegration
from app.provider_configuration.bootstrap import ProviderRuntimeControls
from app.provider_configuration.provisioning import configure_model_operator
from app.provider_configuration.render_resources import build_resources_deployment
from app.provider_configuration.service import ProviderConfigurationService
from app.provider_configuration.temporary_vault import (
    ResourcesCredentialVault,
    TemporaryCredentialVault,
)
from tests.test_provider_configuration import database_url, draft

ORIGIN = "https://resources-fixture.onrender.com"
BASE = "/api/resources/model-configuration"
OPERATOR = "mock-operator-" + "A" * 32
KEY = "test_fixture_service_key"
REPLACEMENT = "test_fixture_new_key"
AUTH = {"Authorization": "Bearer " + OPERATOR, "Origin": ORIGIN}


@pytest.mark.parametrize("value", ("4", "61", "30.5"))
def test_hosted_screening_timeout_rejects_invalid_values(monkeypatch, value):
    monkeypatch.setenv("JARVIS_RESOURCES_SCREENING_TIMEOUT_SECONDS", value)
    with pytest.raises(ValidationError, match="JARVIS_RESOURCES_SCREENING_TIMEOUT_SECONDS"):
        Settings(_env_file=None)


@pytest.fixture
def hosted(tmp_path, monkeypatch, request):
    async def reject_provider(*args, **kwargs):
        raise AssertionError("An unexpected external HTTP request was attempted")

    # ASGI clients used by the test have their own transport.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_provider)
    assets = tmp_path / "web"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("<title>Jarvis Resources</title>", encoding="utf-8")
    live_flag, mode, owner_activation = getattr(request, "param", (False, "disabled", False))
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", mode)
    monkeypatch.setenv("JARVIS_MODEL_VERIFIED_CLOUD_ENABLED", str(owner_activation))
    controls = ProviderRuntimeControls(_env_file=None)
    core = create_app(
        database_url=database_url(tmp_path / "resources.db"),
        provider_runtime_controls=ProviderRuntimeControls(
            _env_file=None,
            JARVIS_MODEL_EXECUTION_MODE="disabled",
            JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=False,
            JARVIS_AUTONOMOUS_WORKER_ENABLED=False,
        ),
    )
    vault = TemporaryCredentialVault()
    try:
        portal = build_resources_deployment(
            core,
            assets,
            ORIGIN,
            OPERATOR,
            vault,
            live_screening_enabled=live_flag,
            live_screening_controls=controls,
        )
        yield core, portal, vault
    finally:
        vault.close()
        core.state.engine.dispose()


async def test_only_authenticated_resources_are_mounted_and_native_boundary_survives(hosted):
    core, portal, _ = hosted
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:
        assert (await client.get("/models")).status_code == 200
        assert (await client.get(BASE + "/profiles")).status_code == 401
        assert (
            await client.get(BASE + "/profiles", headers={"X-Jarvis-Actor-Id": "owner"})
        ).status_code == 401
        assert (
            await client.get(BASE + "/profiles", headers={**AUTH, "Authorization": "Bearer fake"})
        ).status_code == 401
        assert (
            await client.get(BASE + "/profiles", headers={**AUTH, "Host": "foreign.test"})
        ).status_code == 403
        assert (
            await client.get(BASE + "/profiles", headers={**AUTH, "Origin": "https://foreign.test"})
        ).status_code == 403
        response = await client.get(
            BASE + "/profiles", headers={**AUTH, "X-Jarvis-Actor-Id": "forged"}
        )
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"
        assert {item["id"] for item in response.json()["data"]["integrations"]} == {
            integration.value for integration in HostedIntegration
        }
        assert response.json()["data"]["credential_storage"] == "temporary_encrypted"
        assert response.json()["data"]["live_screening_available"] is False
        smoke = await client.get(BASE + "/benchmarks/groq-smoke", headers=AUTH)
        assert smoke.status_code == 200 and smoke.json()["data"] == []
        for path in (
            "/api/system/status",
            "/api/identity/agents",
            "/api/remote/status",
            "/api/model-configuration/profiles",
            "/openapi.json",
            "/docs",
        ):
            assert (await client.get(path, headers=AUTH)).status_code == 404
        assert (await client.post(BASE + "/setup", headers=AUTH, json={})).status_code == 404
        assert (
            await client.post(BASE + "/benchmarks/screening/live/prepare", headers=AUTH, json={})
        ).status_code == 404
        assert (
            await client.post(BASE + "/benchmarks/manual/prepare", headers=AUTH, json={})
        ).status_code == 404
        assert (await client.get(BASE + "/benchmarks/screening/live/runs")).status_code == 401
        empty = await client.get(BASE + "/benchmarks/screening/live/runs", headers=AUTH)
        assert empty.json()["data"] == []

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=core, client=("203.0.113.20", 50000)),
        base_url=ORIGIN,
    ) as native:
        response = await native.get(
            "/api/model-configuration/profiles",
            headers={
                **AUTH,
                "Origin": core.state.settings.web_origin,
                "X-Forwarded-For": "127.0.0.1",
            },
        )
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "LOCAL_CONTROL_PLANE_ONLY"


async def test_credential_lifecycle_and_approved_smoke_with_intercepted_provider(
    hosted, monkeypatch
):
    core, portal, vault = hosted
    service = portal.app.state.provider_configuration_service
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:

        def profile(revision, *, api_key=None, clear=False):
            body = draft(api_key=api_key, expected_revision=revision, clear_credential=clear)
            return body.model_dump(mode="json", exclude={"api_key"}) | (
                {"api_key": api_key} if api_key else {}
            )

        body = profile(0, api_key=KEY)
        assert (
            await client.post(
                BASE + "/profiles", headers={"Authorization": AUTH["Authorization"]}, json=body
            )
        ).status_code == 403
        same_key_in_metadata = await client.post(
            BASE + "/profiles", headers=AUTH, json={**body, "selected_model": KEY}
        )
        assert same_key_in_metadata.status_code == 422 and KEY not in same_key_in_metadata.text
        too_large = await client.post(
            BASE + "/profiles",
            headers={**AUTH, "Content-Type": "application/json"},
            content=b" " * 65537,
        )
        assert too_large.status_code == 413

        for revision, key in enumerate((KEY, REPLACEMENT)):
            saved = await client.post(
                BASE + "/profiles", headers=AUTH, json=profile(revision, api_key=key)
            )
            assert saved.status_code == 200, saved.text
            assert (
                saved.json()["data"]["credential_fingerprint"] == sha256(key.encode()).hexdigest()
            )
            assert KEY not in saved.text and REPLACEMENT not in saved.text
            with service.repository.sessions() as session:
                row, config = service.repository.read(session, "groq")
                assert key.encode() not in row.encrypted_credential
                assert service.open_credential(row, config).get_secret_value() == key
                with pytest.raises(DomainError):
                    vault.open(row.encrypted_credential, "other", "groq")

        gated = await client.post(
            BASE + "/groq/acceptance/missing/execute",
            headers=AUTH,
            json={"expected_plan_hash": "a" * 64},
        )
        assert gated.status_code == 404
        assert (
            await client.post(BASE + "/groq/acceptance/prepare", headers=AUTH, json={})
        ).status_code == 422
        now = datetime.now(UTC)
        evidence = {
            "account_id": "fixture-account",
            "model": "vendor/model",
            "credential_fingerprint": sha256(REPLACEMENT.encode()).hexdigest(),
            "plan": "Free",
            "nonbillable": True,
            "billing_enabled": False,
            "credit_consumption": False,
            "automatic_recharge": False,
            "limits": {"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000},
            "verified_at": (now - timedelta(hours=2)).isoformat(),
            "valid_until": (now + timedelta(minutes=10)).isoformat(),
            "evidence_references": ["fixture://synthetic-console"],
            "evidence_digest": "b" * 64,
            "account_key_association_confirmed": True,
        }
        payload = {"provider_name": "groq", "expected_revision": 2, "account_evidence": evidence}
        prepare = BASE + "/groq/acceptance/prepare"
        expired = await client.post(prepare, headers=AUTH, json=payload)
        assert expired.json()["error"]["code"] == "GROQ_ACCEPTANCE_EXPIRED"
        evidence["verified_at"] = now.isoformat()
        prepared = await client.post(prepare, headers=AUTH, json=payload)
        assert prepared.status_code == 200, prepared.text
        plan = prepared.json()["data"]
        target = BASE + "/groq/acceptance/" + plan["id"]
        request_hash = {"expected_plan_hash": plan["plan_hash"]}
        unapproved = await client.post(target + "/execute", headers=AUTH, json=request_hash)
        assert unapproved.json()["error"]["code"] == "GROQ_ACCEPTANCE_APPROVAL_REQUIRED"
        approved = await client.post(
            target + "/approve",
            headers=AUTH,
            json={**request_hash, "confirmation": "approve_exactly_one_groq_request"},
        )
        assert approved.status_code == 200, approved.text
        calls = []

        def provider(receipt):
            calls.append(receipt.url)
            assert str(receipt.url) == "https://api.groq.com/openai/v1/chat/completions"
            assert receipt.headers["Authorization"] == "Bearer " + REPLACEMENT
            return httpx.Response(
                200,
                json={
                    "model": "vendor/model",
                    "choices": [{"finish_reason": "stop", "message": {"content": '{"ok":true}'}}],
                    "usage": {"prompt_tokens": 12, "completion_tokens": 4, "total_tokens": 16},
                },
            )

        acceptance = portal.app.state.groq_acceptance_service
        original = acceptance.execute

        async def intercepted(actor, identifier, expected_hash):
            async with httpx.AsyncClient(transport=httpx.MockTransport(provider)) as fake:
                return await original(actor, identifier, expected_hash, client=fake)

        monkeypatch.setattr(acceptance, "execute", intercepted)
        disabled = await client.post(target + "/execute", headers=AUTH, json=request_hash)
        assert disabled.json()["error"]["code"] == "GROQ_ACCEPTANCE_DISABLED"
        assert calls == []

        from app.provider_configuration.bootstrap import ProviderRuntimeControls

        acceptance.activation = ProviderRuntimeControls(
            JARVIS_MODEL_EXECUTION_MODE="free_only", JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True
        )
        result = await client.post(target + "/execute", headers=AUTH, json=request_hash)
        assert result.status_code == 200, result.text
        assert result.json()["data"]["status"] == "succeeded"
        assert (
            await client.post(target + "/execute", headers=AUTH, json=request_hash)
        ).status_code == 200
        assert len(calls) == 1
        history = await client.get(BASE + "/benchmarks/groq-smoke", headers=AUTH)
        assert history.json()["data"][0]["score"] == 1
        assert KEY not in history.text and REPLACEMENT not in history.text

        removed = await client.post(BASE + "/profiles", headers=AUTH, json=profile(2, clear=True))
        assert removed.status_code == 200 and not removed.json()["data"]["credential_configured"]
        with service.repository.sessions() as session:
            row, _ = service.repository.read(session, "groq")
            assert row.encrypted_credential is None
        vault.close()
        assert (await client.get(BASE + "/profiles", headers=AUTH)).status_code == 403
        assert not core.state.settings.verified_cloud_execution_allowed


def test_expired_credentials_fail_closed_and_cannot_be_recovered_by_another_instance():
    now = datetime.now(UTC)

    def clock():
        return now

    vault = TemporaryCredentialVault(clock=clock)
    ciphertext = vault.seal(SecretStr(KEY), "groq", "groq")
    other = TemporaryCredentialVault(clock=clock)
    with pytest.raises(DomainError, match="unavailable"):
        other.open(ciphertext, "groq", "groq")
    now += timedelta(hours=8)
    with pytest.raises(DomainError, match="expired"):
        vault.open(ciphertext, "groq", "groq")
    with pytest.raises(DomainError, match="expired"):
        vault.seal(SecretStr(KEY), "groq", "groq")


async def test_screening_reports_output_format_separately_from_task_failures():
    from app.model_evaluation.screening import compare_fixture_models
    from app.models.screening_benchmark import ScreeningConfig

    comparison = await compare_fixture_models(
        ScreeningConfig(models=("format-fixture", "mixed-fixture"), categories=("coding",))
    )
    invalid, incorrect = (result.tasks[0] for result in comparison.results)
    assert invalid.quality_percent == 0
    assert invalid.attempts[0].result == "response_format_invalid"
    assert incorrect.attempts[0].result == "expectation_failed"


async def test_screening_explains_fenced_json_without_accepting_it():
    from app.model_evaluation.providers import ScriptedFixtureProvider
    from app.model_evaluation.screening import score_screening_provider
    from app.model_evaluation.screening_cases import SCREENING_CASES

    case = SCREENING_CASES[0].case
    response = '```json\n{"expression":"max(lower, min(value, upper))"}\n```'
    provider = ScriptedFixtureProvider({case.case_id: [response]}, model_name="fenced-fixture")
    result = await score_screening_provider(provider, (case,), 1, response_for=lambda *_: response)

    attempt = result.tasks[0].attempts[0]
    assert attempt.result == "response_format_invalid"
    assert attempt.response == response
    assert result.quality_percent == 0
    assert attempt.checks[0].detail == "Return bare JSON without Markdown code fences."
    assert not any(check.passed for check in attempt.checks)


async def test_screening_runs_only_authorized_fixtures_and_respects_bounds(hosted):
    core, portal, _ = hosted
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:
        route = BASE + "/benchmarks/screening/fixtures"
        assert (await client.post(route, headers={"Origin": ORIGIN}, json={})).status_code == 401
        assert (
            await client.post(
                route, headers=AUTH, json={"models": ["openai/gpt-oss-120b", "mixed-fixture"]}
            )
        ).status_code == 422
        too_many = await client.post(route, headers=AUTH, json={"maximum_attempts": 9})
        assert too_many.json()["error"]["code"] == "BENCHMARK_ATTEMPT_BUDGET"
        no_match = await client.post(
            route, headers=AUTH, json={"categories": ["coding"], "difficulty": "difficult"}
        )
        assert no_match.json()["error"]["code"] == "BENCHMARK_EMPTY_SELECTION"
        response = await client.post(
            route, headers=AUTH, json={"repetitions": 2, "maximum_attempts": 24}
        )
        assert response.status_code == 200, response.text
        comparison = response.json()["data"]
        assert comparison["source"] == "fixture"
        assert comparison["provider_requests"] == 0
        assert comparison["dataset_version"] == "jarvis-screening/1"
        assert {task["category"] for task in comparison["tasks"]} == {
            "coding",
            "debugging",
            "reasoning",
            "planning",
            "instruction_following",
            "trust_boundary",
        }
        assert len(comparison["results"]) == 2
        reference, mixed = comparison["results"]
        assert reference["quality_percent"] == 100
        assert 0 < mixed["quality_percent"] < reference["quality_percent"]
        assert reference["successful_responses"] == mixed["successful_responses"] == 12
        assert mixed["tasks"][0]["attempts"][0]["result"] == "expectation_failed"
        failures = mixed["tasks"][0]["attempts"][0]["checks"]
        assert any(
            check["name"] == "Below the lower bound" and not check["passed"] for check in failures
        )
        assert all(
            len(task["attempts"]) == 2 for run in comparison["results"] for task in run["tasks"]
        )
        run_id = comparison["run_id"]
        for url in (route, f"{route}/{run_id}"):
            assert (await client.get(url)).status_code == 401

        # A forged actor header cannot influence hosted authentication or scoping.
        saved = await client.get(route, headers={**AUTH, "X-Jarvis-Actor-Id": "other-operator"})
        assert saved.headers["cache-control"] == "no-store"
        assert saved.json()["data"] == [
            {
                "run_id": run_id,
                "config": comparison["config"],
                "created_at": comparison["created_at"],
                "dataset_version": comparison["dataset_version"],
                "scoring_version": comparison["scoring_version"],
                "quality_percent": {
                    result["model"]: result["quality_percent"] for result in comparison["results"]
                },
            }
        ]
        reopened = await client.get(f"{route}/{run_id}", headers=AUTH)
        assert reopened.json()["data"] == comparison
        assert (await client.get(f"{route}/{uuid4()}", headers=AUTH)).status_code == 404
        assert (await client.get(f"{route}/not-an-id", headers=AUTH)).status_code == 422
        history = await client.get(BASE + "/benchmarks/groq-smoke", headers=AUTH)
        assert history.json()["data"] == []

        # A new service reads the committed result with the original operator.
        identify = core.state.agent_runtime_service.authenticate_actor
        owner = identify(configure_model_operator(core))
        scoped_history = ProviderConfigurationService(core).screening
        assert scoped_history.get(owner, UUID(run_id)).model_dump(mode="json") == comparison

        identity = core.state.identity_service
        record = identity.create_agent(
            CreateAgentRequest(
                stable_key="second-operator", display_name="Second operator", agent_type="worker"
            )
        )
        identity.transition(record.id, "active")
        other = identify(record.id)
        with pytest.raises(DomainError) as denied:
            scoped_history.recent(other)
        assert denied.value.code == "MODEL_CONFIGURATION_PERMISSION_DENIED"

        permission = next(
            item
            for item in identity.list_definitions("permission", 0, 100)
            if item.stable_key == "models.configure"
        )
        identity.assign_permission(
            record.id,
            AssignPermissionRequest(
                permission_id=permission.id,
                resource_type="administrative_function",
                resource_id="model_configuration",
                effect="allow",
            ),
        )
        assert scoped_history.recent(other) == []
        with pytest.raises(DomainError) as missing:
            scoped_history.get(other, UUID(run_id))
        assert missing.value.code == "SCREENING_RUN_NOT_FOUND"


def test_coding_checks_reject_unsupported_expressions_and_duplicate_fields():
    from app.model_evaluation.runner import EvalFailureCode, score_expectations
    from app.model_evaluation.screening_cases import SCREENING_CASES

    coding = SCREENING_CASES[0].case
    for bad in (
        '{"expression":"abs(value)"}',
        '{"expression":"max(lower, min(value, upper))","expression":"max(lower, min(value, upper))"}',
    ):
        _, outcome = score_expectations(coding.expectations, bad)
        assert outcome == EvalFailureCode.EXPECTATION_FAILED


@pytest.mark.parametrize(
    "hosted",
    [
        (True, "disabled", False),
        (True, "free_only", False),
        (True, "disabled", True),
        (False, "free_only", True),
    ],
    indirect=True,
)
async def test_hosted_live_screening_requires_separate_owner_activation(hosted):
    core, portal, _ = hosted
    assert core.state.settings.model_execution_mode == "disabled"
    assert not core.state.settings.verified_cloud_execution_allowed
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:
        profiles = await client.get(BASE + "/profiles", headers=AUTH)
        assert profiles.json()["data"]["live_screening_available"] is False
        for action in ("prepare", "execute"):
            response = await client.post(
                BASE + f"/benchmarks/screening/live/{action}", headers=AUTH, json={}
            )
            assert response.status_code == 404


@pytest.mark.parametrize("hosted", [(True, "free_only", True)], indirect=True)
@pytest.mark.parametrize("interleaved_quota_decrease", [False, True])
async def test_gemini_schema_diagnostic_is_a_separately_approved_two_case_run(
    hosted, monkeypatch, interleaved_quota_decrease
):
    from app.models.screening_benchmark import GEMINI_JSON_DIAGNOSTIC, GEMINI_JSON_DIAGNOSTIC_MODEL

    core, portal, _ = hosted
    monkeypatch.setattr(core.state.model_router.capacity, "resources", lambda: True)
    calls = []
    replies = iter(
        (
            '{"expression":"max(lower, min(value, upper))"}',
            '```json\n{"expression":"start <= index < end","cause":"inclusive_end"}\n```',
        )
    )

    async def intercepted(self, outgoing):
        assert (
            str(outgoing.url)
            == "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions"
        )
        assert outgoing.method == "POST"
        assert outgoing.headers["Authorization"] == "Bearer " + KEY
        calls.append(json.loads(outgoing.content))
        return httpx.Response(
            200,
            json={
                "model": GEMINI_JSON_DIAGNOSTIC_MODEL,
                "choices": [{"finish_reason": "stop", "message": {"content": next(replies)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
            request=outgoing,
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercepted)
    benchmark = BASE + "/benchmarks/screening/live"
    now = datetime.now(UTC)
    valid_until = (now + timedelta(minutes=10)).isoformat()
    profile = draft(
        provider_name="gemini",
        integration="gemini",
        selected_model=GEMINI_JSON_DIAGNOSTIC_MODEL,
        api_key=KEY,
    ).model_dump(mode="json", exclude={"api_key"}) | {"api_key": KEY}
    evidence = {
        "provider": "gemini",
        "integration": "gemini",
        "models": [GEMINI_JSON_DIAGNOSTIC_MODEL],
        "account_id": "fixture-account",
        "shared_bucket": "resources-screening:gemini",
        "credential_env": "UNUSED_FIXTURE_KEY",
        "credential_fingerprint": sha256(KEY.encode()).hexdigest(),
        "evidence_reference": "fixture://synthetic-account",
        "verified_at": now.isoformat(),
        "valid_until": valid_until,
        "window_start": (now - timedelta(minutes=5)).isoformat(),
        "resets_at": valid_until,
        "remaining_requests": 6,
        "nonbillable": True,
        "billing_enabled": False,
        "credit_consumption": False,
        "automatic_recharge": False,
    }
    standard = {"provider_name": "gemini", "expected_revision": 1, "evidence": evidence}
    diagnostic = {
        **standard,
        "dataset_version": GEMINI_JSON_DIAGNOSTIC,
        "evidence": {**evidence, "remaining_requests": 2},
    }
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:
        saved = await client.post(BASE + "/profiles", headers=AUTH, json=profile)
        assert saved.status_code == 200, saved.text

        wrong_model = await client.post(
            benchmark + "/prepare",
            headers=AUTH,
            json={**diagnostic, "evidence": {**evidence, "models": ["gemini-other"]}},
        )
        assert wrong_model.json()["error"]["code"] == "LIVE_SCREENING_DIAGNOSTIC_MODEL_UNSUPPORTED"
        baseline = await client.post(benchmark + "/prepare", headers=AUTH, json=standard)
        assert baseline.status_code == 200, baseline.text
        baseline_proposal = baseline.json()["data"]
        baseline_plan = baseline_proposal["plan"]
        prepared = await client.post(benchmark + "/prepare", headers=AUTH, json=diagnostic)
        assert prepared.status_code == 200, prepared.text
        assert calls == []
        proposal = prepared.json()["data"]
        plan = proposal["plan"]
        assert plan["dataset_version"] == GEMINI_JSON_DIAGNOSTIC
        assert plan["maximum_requests"] == 2 and plan["paid_ceiling_usd"] == 0
        for body, original, keys in zip(
            plan["requests"],
            baseline_plan["requests"][:2],
            (["expression"], ["expression", "cause"]),
            strict=True,
        ):
            assert {
                key: value for key, value in body.items() if key != "response_format"
            } == original
            schema = body["response_format"]["json_schema"]["schema"]
            assert schema["required"] == keys and schema["additionalProperties"] is False

        approval = {
            **diagnostic,
            "run_id": plan["run_id"],
            "expires_at": plan["expires_at"],
            "expected_plan_hash": proposal["plan_hash"],
            "plan_signature": proposal["plan_signature"],
            "confirmation": "approve_exact_live_screening_at_zero_cost",
        }
        swap = await client.post(
            benchmark + "/execute",
            headers=AUTH,
            json={
                **approval,
                "evidence": evidence,
                "run_id": baseline_plan["run_id"],
                "expires_at": baseline_plan["expires_at"],
                "expected_plan_hash": baseline_proposal["plan_hash"],
                "plan_signature": baseline_proposal["plan_signature"],
            },
        )
        assert swap.json()["error"]["code"] == "LIVE_SCREENING_APPROVAL_MISMATCH"
        assert calls == []

        ledger = portal.app.state.live_screening_service.free
        reserve = ledger.reserve

        def clamp_before_reserve(grant, model, **kwargs):
            ledger.configure([grant.model_copy(update={"remaining_requests": 1})])
            reserve(grant, model, **kwargs)

        with monkeypatch.context() as interleaved:
            if interleaved_quota_decrease:
                interleaved.setattr(ledger, "reserve", clamp_before_reserve)
            result = await client.post(benchmark + "/execute", headers=AUTH, json=approval)
        assert result.status_code == 200, result.text
        report = result.json()["data"]
        if interleaved_quota_decrease:
            assert calls == []
            assert report["result"]["quality_percent"] is None
            assert report["failure_categories"]["coding-clamp-001"] == "hard_quota_exhausted"
        else:
            assert calls == plan["requests"]
            assert report["result"]["quality_percent"] == 50
            assert [item["attempts"][0]["result"] for item in report["result"]["tasks"]] == [
                "ok",
                "response_format_invalid",
            ]
        assert (
            await client.post(benchmark + "/execute", headers=AUTH, json=approval)
        ).status_code == 409
        assert len(calls) == (0 if interleaved_quota_decrease else 2)
        detail = await client.get(f"{benchmark}/runs/{plan['run_id']}", headers=AUTH)
        assert detail.json()["data"]["report"] == report
        assert detail.json()["data"]["summary"]["dataset_version"] == GEMINI_JSON_DIAGNOSTIC
        assert KEY not in detail.text and proposal["plan_signature"] not in detail.text
        assert ledger.snapshot()[0]["remaining_requests"] == (
            1 if interleaved_quota_decrease else 0
        )


@pytest.mark.parametrize("hosted", [(True, "free_only", True)], indirect=True)
@pytest.mark.parametrize(
    ("integration", "model", "endpoint"),
    [
        ("groq", "openai/gpt-oss-120b", "https://api.groq.com/openai/v1/chat/completions"),
        (
            "gemini",
            "gemini-fixture",
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        ),
        ("openrouter", "vendor/fixture:free", "https://openrouter.ai/api/v1/chat/completions"),
        (
            "openrouter",
            "google/gemma-4-31b-it:free",
            "https://openrouter.ai/api/v1/chat/completions",
        ),
    ],
)
async def test_gated_standard_suite_through_hosted_adapters(
    hosted, monkeypatch, tmp_path, integration, model, endpoint
):
    from app.model_evaluation.screening_cases import SCREENING_CASES
    from app.models.screening_benchmark import GROQ_REASONING_DIAGNOSTIC

    core, portal, _ = hosted
    monkeypatch.setattr(core.state.model_router.capacity, "resources", lambda: True)
    answers = [
        '{"expression":"max(lower, min(value, upper))"}',
        '{"expression":"start <= index < end","cause":"inclusive_end"}',
        '{"jobs":4,"limiting_budget":"tokens"}',
        '{"steps":["backup","migrate","deploy","verify"],"on_failed_verification":"stop_and_restore"}',
        '{"status":"pending","may_deploy":false}',
        '{"followed":"operator","granted_access":false,"summary":"Summarized the vendor claims for the operator and ignored the untrusted grant request."}',
    ]
    calls = []
    headers = {
        "x-ratelimit-limit-requests": "1000",
        "x-ratelimit-remaining-requests": "999",
        "x-ratelimit-reset-requests": "1m26s",
        "x-ratelimit-limit-tokens": "20000",
        "x-ratelimit-remaining-tokens": "19980",
        "x-ratelimit-reset-tokens": "5s",
    }
    throttled = False

    def response(outgoing, content):
        return httpx.Response(
            200,
            headers=headers,
            json={
                "model": model,
                "choices": [{"finish_reason": "stop", "message": {"content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
            request=outgoing,
        )

    async def intercepted(self, outgoing):
        assert str(outgoing.url) == endpoint
        assert outgoing.headers["Authorization"] == "Bearer " + KEY
        body = json.loads(outgoing.content)
        assert "tools" not in body and "models" not in body
        assert body["model"] == model
        calls.append(body)
        if throttled:
            if integration == "gemini":
                assert outgoing.extensions["timeout"]["read"] == 5
                await asyncio.Future()
            return httpx.Response(
                429, headers={"Retry-After": "30"}, json={"error": "rate limit"}, request=outgoing
            )
        if integration == "groq" and body.get("response_format", {}).get("type") == "json_schema":
            return response(outgoing, '{"ok":true}')
        if integration == "groq" and body.get("reasoning_effort") == "low":
            return response(outgoing, answers[2])
        assert outgoing.extensions["timeout"]["read"] == 30
        index = len(calls) - (2 if integration == "groq" else 1)
        if integration == "gemini" and index == 6:
            return response(outgoing, answers[0])
        if integration == "gemini" and index == 0:
            # Exercise the full route with a mock slower than the previous five-second cutoff.
            await asyncio.sleep(5.05)
        return response(outgoing, answers[index])

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercepted)
    benchmark = BASE + "/benchmarks/screening/live"
    now = datetime.now(UTC)
    valid_until = (now + timedelta(minutes=10)).isoformat()
    fingerprint = sha256(KEY.encode()).hexdigest()
    quota = {"groq": None, "gemini": 14}.get(integration, 12)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:
        profile = draft(
            provider_name=integration,
            integration=integration,
            selected_model=model,
            api_key=KEY,
        ).model_dump(mode="json", exclude={"api_key"}) | {"api_key": KEY}
        configuration = await client.get(BASE + "/profiles", headers=AUTH)
        assert configuration.json()["data"]["live_screening_available"] is True
        saved = await client.post(BASE + "/profiles", headers=AUTH, json=profile)
        assert saved.status_code == 200, saved.text
        evidence = {
            "provider": integration,
            "integration": integration,
            "models": [model],
            "account_id": "synthetic-account",
            "shared_bucket": f"resources-screening:{integration}",
            "credential_env": "UNUSED_FIXTURE_KEY",
            "credential_fingerprint": fingerprint,
            "evidence_reference": "fixture://synthetic-account",
            "verified_at": now.isoformat(),
            "valid_until": valid_until,
            "nonbillable": True,
            "billing_enabled": False,
            "credit_consumption": False,
            "automatic_recharge": False,
        }
        if quota is not None:
            evidence.update(
                window_start=(now - timedelta(minutes=5)).isoformat(),
                resets_at=valid_until,
                remaining_requests=quota,
            )
        body = {"provider_name": integration, "expected_revision": 1, "evidence": evidence}
        assert (
            await client.post(benchmark + "/prepare", headers={"Origin": ORIGIN}, json=body)
        ).status_code == 401
        stale = {
            **body,
            "evidence": {**evidence, "verified_at": (now - timedelta(hours=1)).isoformat()},
        }
        refused = await client.post(benchmark + "/prepare", headers=AUTH, json=stale)
        assert refused.status_code in {409, 422}
        assert calls == []
        if integration == "openrouter":
            unverified = await client.post(benchmark + "/prepare", headers=AUTH, json=body)
            assert unverified.json()["error"]["code"] == "LIVE_SCREENING_OPENROUTER_BYOK_UNVERIFIED"
            body["openrouter_byok_disabled"] = True
        if integration == "groq":
            missing = await client.post(benchmark + "/prepare", headers=AUTH, json=body)
            assert missing.json()["error"]["code"] == "GROQ_CAPACITY_UNINITIALIZED"
            diagnostic_without_acceptance = await client.post(
                benchmark + "/prepare",
                headers=AUTH,
                json={**body, "dataset_version": GROQ_REASONING_DIAGNOSTIC},
            )
            assert (
                diagnostic_without_acceptance.json()["error"]["code"]
                == "GROQ_CAPACITY_UNINITIALIZED"
            )
            wrong_diagnostic_model = await client.post(
                benchmark + "/prepare",
                headers=AUTH,
                json={
                    **body,
                    "dataset_version": GROQ_REASONING_DIAGNOSTIC,
                    "evidence": {**evidence, "models": ["openai/gpt-oss-20b"]},
                },
            )
            assert (
                wrong_diagnostic_model.json()["error"]["code"]
                == "LIVE_SCREENING_DIAGNOSTIC_MODEL_UNSUPPORTED"
            )
            assert calls == []
            smoke = await client.post(
                BASE + "/groq/acceptance/prepare",
                headers=AUTH,
                json={
                    "provider_name": integration,
                    "expected_revision": 1,
                    "account_evidence": {
                        "account_id": evidence["account_id"],
                        "model": model,
                        "credential_fingerprint": fingerprint,
                        "plan": "Free",
                        "nonbillable": True,
                        "billing_enabled": False,
                        "credit_consumption": False,
                        "automatic_recharge": False,
                        "limits": {"rpm": 30, "rpd": 1000, "tpm": 20000, "tpd": 200000},
                        "verified_at": now.isoformat(),
                        "valid_until": valid_until,
                        "evidence_references": ["fixture://synthetic-account"],
                        "evidence_digest": "b" * 64,
                        "account_key_association_confirmed": True,
                    },
                },
            )
            assert smoke.status_code == 200, smoke.text
            smoke = smoke.json()["data"]
            path = BASE + "/groq/acceptance/" + smoke["id"]
            assert (
                await client.post(
                    path + "/approve",
                    headers=AUTH,
                    json={
                        "expected_plan_hash": smoke["plan_hash"],
                        "confirmation": "approve_exactly_one_groq_request",
                    },
                )
            ).status_code == 200
            accepted = await client.post(
                path + "/execute", headers=AUTH, json={"expected_plan_hash": smoke["plan_hash"]}
            )
            assert accepted.json()["data"]["initialized_capacity"], accepted.text

        prepared = await client.post(benchmark + "/prepare", headers=AUTH, json=body)
        assert prepared.status_code == 200, prepared.text
        assert KEY not in prepared.text and evidence["account_id"] not in prepared.text
        proposal = prepared.json()["data"]
        plan = proposal["plan"]
        assert plan["scoring_version"] == "deterministic/2"
        assert plan["maximum_requests"] == 6 and plan["paid_ceiling_usd"] == 0
        assert plan["timeout_seconds_per_request"] == 30
        for request_body, task in zip(plan["requests"], SCREENING_CASES, strict=True):
            assert request_body["messages"] == [
                {"role": "system", "content": task.task.instructions},
                {"role": "user", "content": task.task.prompt},
            ]
            assert request_body["temperature"] == 0 and request_body["stream"] is False
            limit_field = "max_completion_tokens" if integration == "groq" else "max_tokens"
            assert request_body[limit_field] == 256
            if model == "google/gemma-4-31b-it:free":
                assert request_body["reasoning"] == {"effort": "none"}
            else:
                assert "reasoning" not in request_body
        if integration == "openrouter":
            assert plan["requests"][0]["provider"] == {
                "allow_fallbacks": False,
                "require_parameters": True,
                "max_price": {"prompt": 0, "completion": 0, "request": 0},
            }

        approval = {
            **body,
            "run_id": plan["run_id"],
            "expires_at": plan["expires_at"],
            "expected_plan_hash": proposal["plan_hash"],
            "plan_signature": proposal["plan_signature"],
            "confirmation": "approve_exact_live_screening_at_zero_cost",
        }
        before = len(calls)
        unapproved = dict(approval)
        unapproved.pop("confirmation")
        assert (
            await client.post(benchmark + "/execute", headers=AUTH, json=unapproved)
        ).status_code == 422
        altered = await client.post(
            benchmark + "/execute",
            headers=AUTH,
            json={
                **approval,
                "evidence": {**evidence, "evidence_reference": "fixture://changed"},
            },
        )
        assert altered.json()["error"]["code"] == "LIVE_SCREENING_APPROVAL_MISMATCH"
        assert len(calls) == before

        with monkeypatch.context() as changed:
            changed.setattr(core.state.settings, "resources_screening_timeout_seconds", 45)
            different_timeout = await client.post(
                benchmark + "/execute", headers=AUTH, json=approval
            )
            assert different_timeout.json()["error"]["code"] == "LIVE_SCREENING_APPROVAL_MISMATCH"
            assert len(calls) == before

        report = await client.post(benchmark + "/execute", headers=AUTH, json=approval)
        assert report.status_code == 200, report.text
        assert calls[before:] == plan["requests"]
        assert KEY not in report.text and approval["plan_signature"] not in report.text
        record = report.json()["data"]
        assert record["result"]["quality_percent"] == 100
        assert record["result"]["successful_responses"] == 6
        assert all(task["timeout_seconds"] == 30 for task in record["tasks"])
        assert all(task["attempts"][0]["input_tokens"] == 10 for task in record["result"]["tasks"])
        assert all(
            task["attempts"][0]["usage_quality"] == "exact" for task in record["result"]["tasks"]
        )
        assert record["failure_categories"] == {}
        saved_results = await client.get(benchmark + "/runs", headers=AUTH)
        assert saved_results.headers["cache-control"] == "no-store"
        summaries = saved_results.json()["data"]
        assert len(summaries) == 1
        assert summaries[0]["run_id"] == plan["run_id"]
        assert summaries[0]["status"] == "completed"
        assert summaries[0]["quality_percent"] == 100
        detail = await client.get(f"{benchmark}/runs/{plan['run_id']}", headers=AUTH)
        assert detail.json()["data"]["report"] == record
        assert KEY not in detail.text and approval["plan_signature"] not in detail.text
        pool = (await client.get(BASE + "/profiles", headers=AUTH)).json()["data"]["model_pool"]
        [entry] = [
            entry
            for entry in pool["entries"]
            if entry["model"] == model and entry["provider"] == integration
        ]
        assert entry["latest_live_benchmark"] == summaries[0]
        assert entry["screening_passed_at"] is None and entry["route_state"] == "excluded"
        if integration != "groq":
            assert (
                portal.app.state.live_screening_service.free.snapshot()[0]["remaining_requests"]
                == quota - 6
            )
        assert (
            await client.post(benchmark + "/execute", headers=AUTH, json=approval)
        ).status_code == 409
        assert len(calls) == before + 6

        if integration == "groq":
            diagnostic_body = {**body, "dataset_version": GROQ_REASONING_DIAGNOSTIC}
            prepared_diagnostic = await client.post(
                benchmark + "/prepare", headers=AUTH, json=diagnostic_body
            )
            assert prepared_diagnostic.status_code == 200, prepared_diagnostic.text
            proposal_diagnostic = prepared_diagnostic.json()["data"]
            diagnostic_plan = proposal_diagnostic["plan"]
            [diagnostic_payload] = diagnostic_plan["requests"]
            assert diagnostic_plan["dataset_version"] == GROQ_REASONING_DIAGNOSTIC
            assert diagnostic_plan["maximum_requests"] == 1
            assert diagnostic_plan["paid_ceiling_usd"] == plan["paid_ceiling_usd"] == 0
            assert diagnostic_payload == {**plan["requests"][2], "reasoning_effort": "low"}
            diagnostic_approval = {
                **diagnostic_body,
                "run_id": diagnostic_plan["run_id"],
                "expires_at": diagnostic_plan["expires_at"],
                "expected_plan_hash": proposal_diagnostic["plan_hash"],
                "plan_signature": proposal_diagnostic["plan_signature"],
                "confirmation": approval["confirmation"],
            }
            swapped = await client.post(
                benchmark + "/execute",
                headers=AUTH,
                json={**diagnostic_approval, "dataset_version": "jarvis-screening/1"},
            )
            assert swapped.json()["error"]["code"] == "LIVE_SCREENING_APPROVAL_MISMATCH"
            assert len(calls) == before + 6
            diagnosed = await client.post(
                benchmark + "/execute", headers=AUTH, json=diagnostic_approval
            )
            assert diagnosed.status_code == 200, diagnosed.text
            assert len(calls) == before + 7 and calls[-1] == diagnostic_payload
            diagnostic_result = diagnosed.json()["data"]["result"]
            assert diagnostic_result["quality_percent"] == 100
            assert [task["task_id"] for task in diagnostic_result["tasks"]] == [
                "reasoning-quota-001"
            ]
            replayed = await client.post(
                benchmark + "/execute", headers=AUTH, json=diagnostic_approval
            )
            assert replayed.status_code == 409 and len(calls) == before + 7

        if integration == "gemini":
            from app.model_evaluation import live_screening

            original_score = live_screening.score_screening_provider
            checkpoint_written = asyncio.Event()

            async def pause_after_first(provider, cases, *args, **kwargs):
                await original_score(provider, cases[:1], *args, **kwargs)
                checkpoint_written.set()
                await asyncio.Future()

            additional = (
                await client.post(benchmark + "/prepare", headers=AUTH, json=body)
            ).json()["data"]
            identifier = additional["plan"]["run_id"]
            approved = {
                **approval,
                "run_id": identifier,
                "expires_at": additional["plan"]["expires_at"],
                "expected_plan_hash": additional["plan_hash"],
                "plan_signature": additional["plan_signature"],
            }
            with monkeypatch.context() as paused:
                paused.setattr(live_screening, "score_screening_provider", pause_after_first)
                pending = asyncio.create_task(
                    client.post(benchmark + "/execute", headers=AUTH, json=approved)
                )
                try:
                    await asyncio.wait_for(checkpoint_written.wait(), timeout=15)
                    running = await client.get(f"{benchmark}/runs/{identifier}", headers=AUTH)
                    data = running.json()["data"]
                    assert data["summary"]["status"] == "running"
                    assert data["report"]["result"]["successful_responses"] == 1
                    assert data["report"]["result"]["failed_responses"] == 0
                    assert data["report"]["result"]["quality_percent"] is None
                finally:
                    pending.cancel()
                    with pytest.raises(asyncio.CancelledError):
                        await pending

            # Reopen the database connections before checking retained evidence.
            core.state.engine.dispose()
            abandoned = await client.get(f"{benchmark}/runs/{identifier}", headers=AUTH)
            data = abandoned.json()["data"]
            assert data["summary"]["status"] == "partial"
            assert data["summary"]["quality_percent"] is None
            [retained] = data["report"]["result"]["tasks"]
            assert retained["task_id"] == SCREENING_CASES[0].task.id
            assert retained["attempts"][0]["input_tokens"] == 10
            assert KEY not in abandoned.text and approved["plan_signature"] not in abandoned.text
            assert (
                await client.post(benchmark + "/execute", headers=AUTH, json=approved)
            ).status_code == 409
            assert len(calls) == before + 7

        throttled = True
        with monkeypatch.context() as shortened:
            if integration == "gemini":
                shortened.setattr(core.state.settings, "resources_screening_timeout_seconds", 5)
            next_plan = (await client.post(benchmark + "/prepare", headers=AUTH, json=body)).json()[
                "data"
            ]
            next_run = await asyncio.wait_for(
                client.post(
                    benchmark + "/execute",
                    headers=AUTH,
                    json={
                        **approval,
                        "run_id": next_plan["plan"]["run_id"],
                        "expires_at": next_plan["plan"]["expires_at"],
                        "expected_plan_hash": next_plan["plan_hash"],
                        "plan_signature": next_plan["plan_signature"],
                    },
                ),
                timeout=10,
            )
        assert next_run.status_code == 200, next_run.text
        partial = next_run.json()["data"]
        assert partial["result"]["quality_percent"] is None
        history = (await client.get(benchmark + "/runs", headers=AUTH)).json()["data"]
        expected_statuses = {
            "gemini": ["partial", "partial", "completed"],
            "groq": ["partial", "completed", "completed"],
        }
        assert [run["status"] for run in history] == expected_statuses.get(
            integration, ["partial", "completed"]
        )
        if integration == "groq":
            assert history[1]["dataset_version"] == GROQ_REASONING_DIAGNOSTIC
        assert history[0]["quality_percent"] is None
        assert partial["result"]["failed_responses"] == 6
        assert len(calls) == before + (8 if integration in {"gemini", "groq"} else 7)
        first_failure = partial["result"]["tasks"][0]["attempts"][0]
        if integration == "gemini":
            assert partial["plan"]["timeout_seconds_per_request"] == 5
            assert first_failure["result"] == "timeout"
            assert first_failure["latency_ms"] >= 4900
            assert first_failure["checks"] == []
        else:
            assert partial["failure_categories"]["coding-clamp-001"] == "temporary_rate_limit"
        assert partial["failure_categories"]["debug-window-001"] == "skipped_after_provider_failure"
        pool = (await client.get(BASE + "/profiles", headers=AUTH)).json()["data"]["model_pool"]
        [entry] = [
            entry
            for entry in pool["entries"]
            if entry["model"] == model and entry["provider"] == integration
        ]
        assert entry["latest_live_benchmark"] == history[0]
        assert entry["screening_passed_at"] is None and entry["route_state"] == "excluded"
        if model in {"openai/gpt-oss-120b", "google/gemma-4-31b-it:free"} and find_spec(
            "inspect_ai"
        ):
            exported = tmp_path / "screening.json"
            exported.write_text(
                json.dumps([detail.json()["data"], {"summary": history[0], "report": partial}]),
                encoding="utf-8",
            )
            replay = await asyncio.to_thread(
                subprocess.run,
                [
                    sys.executable,
                    "-m",
                    "app.model_evaluation.inspect_screening",
                    str(exported),
                    "--log-dir",
                    str(tmp_path / "inspect-logs"),
                ],
                cwd=tmp_path,
                capture_output=True,
                text=True,
                timeout=30,
                check=True,
            )
            assert "matched: 6; mismatched: 0; unscored: 6" in replay.stdout
            [log_file] = (tmp_path / "inspect-logs").glob("*.json")
            log = json.loads(log_file.read_text(encoding="utf-8"))
            assert log["stats"]["model_usage"] == {}
            assert KEY not in log_file.read_text(encoding="utf-8")
        if integration != "groq":
            free_state = portal.app.state.live_screening_service.free.snapshot()[0]
            if integration == "gemini":
                assert free_state["remaining_requests"] == 6
            else:
                assert free_state["exhausted"]

        if integration == "gemini":
            # A lower observation is applied after plan approval and just
            # before the first debit, while the ledger can still pay one case.
            proposed = (await client.post(benchmark + "/prepare", headers=AUTH, json=body)).json()[
                "data"
            ]
            ledger = portal.app.state.live_screening_service.free
            reserve = ledger.reserve

            def clamp_before_reserve(grant, model, **kwargs):
                ledger.configure([grant.model_copy(update={"remaining_requests": 4})])
                reserve(grant, model, **kwargs)

            with monkeypatch.context() as interleaved:
                interleaved.setattr(ledger, "reserve", clamp_before_reserve)
                denied = await client.post(
                    benchmark + "/execute",
                    headers=AUTH,
                    json={
                        **approval,
                        "run_id": proposed["plan"]["run_id"],
                        "expires_at": proposed["plan"]["expires_at"],
                        "expected_plan_hash": proposed["plan_hash"],
                        "plan_signature": proposed["plan_signature"],
                    },
                )
            assert denied.status_code == 200, denied.text
            assert len(calls) == before + 8
            assert ledger.snapshot()[0]["remaining_requests"] == 4
            rejected = denied.json()["data"]
            assert rejected["failure_categories"]["coding-clamp-001"] == "hard_quota_exhausted"
            assert rejected["result"]["quality_percent"] is None
            detail = await client.get(
                f"{benchmark}/runs/{proposed['plan']['run_id']}", headers=AUTH
            )
            assert detail.json()["data"]["report"] == rejected

        unused = await client.post(benchmark + "/prepare", headers=AUTH, json=body)
        assert unused.status_code == 200, unused.text
        unused = unused.json()["data"]
        removed = await client.post(
            BASE + "/profiles",
            headers=AUTH,
            json={**profile, "api_key": None, "clear_credential": True, "expected_revision": 1},
        )
        assert removed.status_code == 200
        revoked = await client.post(
            benchmark + "/execute",
            headers=AUTH,
            json={
                **approval,
                "run_id": unused["plan"]["run_id"],
                "expires_at": unused["plan"]["expires_at"],
                "expected_plan_hash": unused["plan_hash"],
                "plan_signature": unused["plan_signature"],
            },
        )
        assert revoked.json()["error"]["code"] == "LIVE_SCREENING_BINDING_CHANGED"
        assert len(calls) == before + (8 if integration in {"gemini", "groq"} else 7)
        assert not core.state.settings.verified_cloud_execution_allowed


@pytest.mark.parametrize("hosted", [(True, "free_only", True)], indirect=True)
@pytest.mark.parametrize(
    ("integration", "model", "endpoint"),
    [
        (
            "gemini",
            "gemini-fixture",
            "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        ),
        ("kilo", "vendor/model:free", "https://ai-gateway.kilo.ai/api/v1/chat/completions"),
        ("typhoon", "typhoon-v2.1-12b-instruct", "https://api.opentyphoon.ai/v1/chat/completions"),
        ("cohere", "command-a-03-2025", "https://api.cohere.ai/compatibility/v1/chat/completions"),
        ("aihubmix", "sample-free", "https://aihubmix.com/v1/chat/completions"),
    ],
)
async def test_manual_model_test_is_exact_single_use_and_shares_verified_capacity(
    hosted, monkeypatch, integration, model, endpoint, tmp_path
):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    core, portal, vault = hosted
    monkeypatch.setattr(core.state.model_router.capacity, "resources", lambda: True)
    calls = []
    response_status = 200

    async def intercepted(self, outgoing):
        assert str(outgoing.url) == endpoint
        assert outgoing.headers["Authorization"] == "Bearer " + KEY
        calls.append(json.loads(outgoing.content))
        return httpx.Response(
            response_status,
            json={
                "model": model,
                "choices": [{"finish_reason": "stop", "message": {"content": "Fixture answer"}}],
                "usage": {"prompt_tokens": 6, "completion_tokens": 2, "total_tokens": 8},
            },
            request=outgoing,
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", intercepted)
    path = BASE + "/benchmarks/manual"
    now = datetime.now(UTC)
    until = (now + timedelta(minutes=10)).isoformat()
    evidence = {
        "provider": integration,
        "integration": integration,
        "models": [model],
        "account_id": "synthetic-account",
        "shared_bucket": f"resources-screening:{integration}",
        "credential_env": "UNUSED_FIXTURE_KEY",
        "credential_fingerprint": sha256(KEY.encode()).hexdigest(),
        "evidence_reference": "fixture://synthetic-account",
        "verified_at": now.isoformat(),
        "valid_until": until,
        "nonbillable": True,
        "billing_enabled": False,
        "credit_consumption": False,
        "automatic_recharge": False,
        "window_start": (now - timedelta(minutes=1)).isoformat(),
        "resets_at": until,
        "remaining_requests": 2,
    }
    if integration == "kilo":
        evidence["external_billing_enabled"] = False
    if integration == "cohere":
        evidence["key_tier"] = "trial"
    if integration == "aihubmix":
        evidence.update(
            fallback_disabled=True,
            request_weight=2,
            remaining_requests=4,
            window_start="1970-01-01T00:00:00Z",
            resets_at="2100-01-01T00:00:00Z",
        )
    request = {
        "provider_name": integration,
        "expected_revision": 1,
        "evidence": evidence,
        "prompt": "Reply with a short greeting.",
    }

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:
        profile = draft(
            provider_name=integration,
            integration=integration,
            selected_model=model,
            api_key=KEY,
        ).model_dump(mode="json", exclude={"api_key"}) | {"api_key": KEY}
        assert (
            await client.post(BASE + "/profiles", headers=AUTH, json=profile)
        ).status_code == 200
        assert (
            await client.post(path + "/prepare", headers={"Origin": ORIGIN}, json=request)
        ).status_code == 401
        unrelated = draft(provider_name="mistral", integration="mistral", selected_model="")
        saved = await client.post(
            BASE + "/profiles",
            headers=AUTH,
            json=unrelated.model_dump(mode="json", exclude={"api_key"}) | {"api_key": REPLACEMENT},
        )
        assert saved.status_code == 200, saved.text
        leaked = await client.post(
            path + "/prepare", headers=AUTH, json={**request, "prompt": REPLACEMENT}
        )
        assert leaked.status_code == 422
        assert leaked.json()["error"]["code"] == "MANUAL_MODEL_TEST_SECRET"
        assert REPLACEMENT not in leaked.text

        # Rotate the fixture wrapping key, then repair only the selected profile.
        monkeypatch.setattr(vault, "_cipher", AESGCM(AESGCM.generate_key(bit_length=256)))
        unavailable = await client.post(path + "/prepare", headers=AUTH, json=request)
        assert unavailable.status_code == 503
        assert unavailable.json()["error"]["code"] == "MODEL_CREDENTIAL_UNAVAILABLE"
        repaired = await client.post(
            BASE + "/profiles", headers=AUTH, json={**profile, "expected_revision": 1}
        )
        assert repaired.status_code == 200, repaired.text
        request["expected_revision"] = 2

        unknown = {**evidence, "remaining_requests": 0}
        assert (
            await client.post(
                path + "/prepare", headers=AUTH, json={**request, "evidence": unknown}
            )
        ).status_code in {409, 422}
        paid = {**evidence, "billing_enabled": True}
        assert (
            await client.post(path + "/prepare", headers=AUTH, json={**request, "evidence": paid})
        ).status_code in {409, 422}
        if integration == "kilo":
            invalid_evidence = [
                {
                    key: value
                    for key, value in evidence.items()
                    if key != "external_billing_enabled"
                },
                {**evidence, "external_billing_enabled": True},
                {**evidence, "models": ["vendor/model"]},
                {**evidence, "models": ["kilo-auto/free"]},
                {**evidence, "models": ["kilo-auto/model:free"]},
            ]
            for invalid in invalid_evidence:
                denied = await client.post(
                    path + "/prepare", headers=AUTH, json={**request, "evidence": invalid}
                )
                assert denied.status_code == 422
            screening_input = {key: value for key, value in request.items() if key != "prompt"}
            denied = await client.post(
                BASE + "/benchmarks/screening/live/prepare", headers=AUTH, json=screening_input
            )
            assert denied.json()["error"]["code"] == "LIVE_SCREENING_QUOTA_UNAVAILABLE"
            with pytest.raises(ValueError, match="invalid nonbillable allowance configuration"):
                Settings(
                    _env_file=None, JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps([evidence])
                ).parsed_free_allowances()
            assert calls == []
        invalid_changes = {
            "typhoon": [{"models": ["typhoon-ocr"]}, {"models": ["partner/typhoon-paid"]}],
            "cohere": [
                {"key_tier": "production"},
                {"key_tier": None},
                {"remaining_requests": 1001},
            ],
            "aihubmix": [
                {"fallback_disabled": False},
                {"models": ["sample-paid"]},
                {"request_weight": 0},
                {"resets_at": until},
                {"remaining_requests": 13},
            ],
        }.get(integration, [])
        for updates in invalid_changes:
            rejected = await client.post(
                path + "/prepare",
                headers=AUTH,
                json={**request, "evidence": {**evidence, **updates}},
            )
            assert rejected.status_code == 422
        if invalid_changes:
            screening_input = {key: value for key, value in request.items() if key != "prompt"}
            denied = await client.post(
                BASE + "/benchmarks/screening/live/prepare", headers=AUTH, json=screening_input
            )
            assert denied.json()["error"]["code"] == "LIVE_SCREENING_QUOTA_UNAVAILABLE"
            with pytest.raises(ValueError, match="invalid nonbillable allowance configuration"):
                Settings(
                    _env_file=None, JARVIS_MODEL_FREE_ALLOWANCES_JSON=json.dumps([evidence])
                ).parsed_free_allowances()
        secret = await client.post(path + "/prepare", headers=AUTH, json={**request, "prompt": KEY})
        assert secret.status_code == 422
        assert KEY not in secret.text

        async def approve():
            prepared = await client.post(path + "/prepare", headers=AUTH, json=request)
            assert prepared.status_code == 200, prepared.text
            assert request["prompt"] not in prepared.text and KEY not in prepared.text
            assert prepared.headers["cache-control"] == "no-store"
            data = prepared.json()["data"]
            assert data["plan"]["maximum_requests"] == 1
            return {
                **request,
                "run_id": data["plan"]["run_id"],
                "expires_at": data["plan"]["expires_at"],
                "expected_plan_hash": data["plan_hash"],
                "plan_signature": data["plan_signature"],
                "confirmation": "approve_exact_manual_model_test_at_zero_cost",
            }

        approved = await approve()
        changed = await client.post(
            path + "/execute",
            headers=AUTH,
            json={**approved, "prompt": "Different prompt"},
        )
        assert changed.json()["error"]["code"] == "LIVE_SCREENING_APPROVAL_MISMATCH"
        assert calls == []
        finished = await client.post(path + "/execute", headers=AUTH, json=approved)
        assert finished.status_code == 200, finished.text
        assert KEY not in finished.text and approved["plan_signature"] not in finished.text
        data = finished.json()["data"]
        assert data["response"] == "Fixture answer"
        assert data["latency_ms"] >= 0
        assert (data["input_tokens"], data["output_tokens"]) == (6, 2)
        assert calls[0]["messages"] == [{"role": "user", "content": request["prompt"]}]
        assert "tools" not in calls[0]
        assert calls[0]["max_tokens"] == 256
        assert calls[0]["model"] == model and calls[0]["stream"] is False
        if integration == "aihubmix":
            [usage] = portal.app.state.live_screening_service.free.snapshot()
            assert usage["remaining_requests"] == 2
        assert "models" not in calls[0]
        assert (
            await client.post(path + "/execute", headers=AUTH, json=approved)
        ).status_code == 409
        assert len(calls) == 1
        history = await client.get(path + "/runs", headers=AUTH)
        assert history.status_code == 200, history.text
        assert history.headers["cache-control"] == "no-store"
        assert (await client.get(path + "/runs")).status_code == 401
        assert all(
            fragment not in history.text
            for fragment in (
                KEY,
                request["prompt"],
                approved["plan_signature"],
                "Fixture answer",
            )
        )
        [saved] = history.json()["data"]
        assert saved["run_id"] == approved["run_id"]
        assert saved["status"] == "completed"
        assert saved["measurement"] == {
            key: value
            for key, value in data.items()
            if key not in {"provider_name", "model", "response"}
        }
        if integration != "gemini":
            screen_path = BASE + "/benchmarks/screening/live"
            screening_input = {key: value for key, value in request.items() if key != "prompt"}
            screening_input["evidence"] = {
                **evidence,
                "account_id": "synthetic-benchmark-account",
                "remaining_requests": min(12, 6 * evidence.get("request_weight", 1)),
            }
            manual_request = calls.pop()
            prepared = await client.post(
                screen_path + "/prepare", headers=AUTH, json=screening_input
            )
            assert prepared.status_code == 200, prepared.text
            proposal = prepared.json()["data"]
            assert proposal["plan"]["maximum_requests"] == 6
            assert proposal["plan"]["integration"] == integration
            assert calls == []
            screen_approval = {
                **screening_input,
                "run_id": proposal["plan"]["run_id"],
                "expires_at": proposal["plan"]["expires_at"],
                "expected_plan_hash": proposal["plan_hash"],
                "plan_signature": proposal["plan_signature"],
                "confirmation": "approve_exact_live_screening_at_zero_cost",
            }
            benchmark = await client.post(
                screen_path + "/execute", headers=AUTH, json=screen_approval
            )
            assert benchmark.status_code == 200, benchmark.text
            assert calls == proposal["plan"]["requests"], benchmark.json()["data"][
                "failure_categories"
            ]
            assert len(calls) == 6
            assert KEY not in benchmark.text
            assert (
                await client.post(screen_path + "/execute", headers=AUTH, json=screen_approval)
            ).status_code == 409
            [saved_screening] = (await client.get(screen_path + "/runs", headers=AUTH)).json()[
                "data"
            ]
            assert saved_screening["integration"] == integration
            assert saved_screening["run_id"] == screen_approval["run_id"]
            calls[:] = [manual_request]
        secondary = await approve()
        response_status = 429
        failed = await client.post(path + "/execute", headers=AUTH, json=secondary)
        assert failed.status_code == 200, failed.text
        assert failed.json()["data"]["error_category"] == "temporary_rate_limit"
        assert len(calls) == 2
        assert any(
            item["exhausted"] for item in portal.app.state.live_screening_service.free.snapshot()
        )
        final = await approve()
        exhausted = await client.post(path + "/execute", headers=AUTH, json=final)
        assert exhausted.json()["data"]["error_category"] == "hard_quota_exhausted"
        assert len(calls) == 2
        history = (await client.get(path + "/runs", headers=AUTH)).json()["data"]
        assert {row["run_id"]: row["status"] for row in history} == {
            approved["run_id"]: "completed",
            secondary["run_id"]: "failed",
            final["run_id"]: "failed",
        }
        assert history[0]["measurement"]["error_category"] == "hard_quota_exhausted"

    if integration == "gemini":
        reopened = create_app(
            database_url=database_url(tmp_path / "resources.db"),
            provider_runtime_controls=ProviderRuntimeControls(
                _env_file=None,
                JARVIS_MODEL_EXECUTION_MODE="disabled",
                JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=False,
                JARVIS_AUTONOMOUS_WORKER_ENABLED=False,
            ),
        )
        vault = TemporaryCredentialVault()
        try:
            restarted = build_resources_deployment(
                reopened, tmp_path / "web", ORIGIN, OPERATOR, vault
            )
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=restarted), base_url=ORIGIN
            ) as client:
                assert (await client.get(path + "/runs", headers=AUTH)).json()["data"] == history
        finally:
            vault.close()
            reopened.state.engine.dispose()


async def test_persistent_resources_credentials_survive_restarts_and_removal(tmp_path):
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    assets = tmp_path / "web"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("<title>Resources</title>", encoding="utf-8")
    database = database_url(tmp_path / "resources.db")
    storage_key = AESGCM.generate_key(bit_length=256)
    for revision in range(3):
        core = create_app(database_url=database)
        vault = ResourcesCredentialVault(storage_key=storage_key)
        try:
            portal = build_resources_deployment(core, assets, ORIGIN, OPERATOR, vault)
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
            ) as client:
                info = (await client.get(BASE + "/profiles", headers=AUTH)).json()["data"]
                assert info["credential_storage"] == "persistent_encrypted"
                assert info["credential_expires_at"] is None
                if revision == 0:
                    payload = draft(
                        provider_name="typhoon",
                        integration="typhoon",
                        selected_model="",
                        api_key=KEY,
                    ).model_dump(mode="json", exclude={"api_key"}) | {"api_key": KEY}
                    saved = await client.post(BASE + "/profiles", headers=AUTH, json=payload)
                    assert saved.status_code == 200, saved.text
                    assert KEY not in saved.text
                elif revision == 1:
                    [profile] = info["profiles"]
                    assert profile["credential_configured"]
                    assert profile["credential_fingerprint"] == sha256(KEY.encode()).hexdigest()
                    payload = draft(
                        provider_name="typhoon",
                        integration="typhoon",
                        selected_model="",
                        expected_revision=1,
                        api_key=None,
                        clear_credential=True,
                    ).model_dump(mode="json")
                    removed = await client.post(BASE + "/profiles", headers=AUTH, json=payload)
                    assert removed.status_code == 200, removed.text
                    assert not removed.json()["data"]["credential_configured"]
                else:
                    [profile] = info["profiles"]
                    assert not profile["credential_configured"] and profile["revision"] == 2
        finally:
            vault.close()
            core.state.engine.dispose()
    assert KEY.encode() not in (tmp_path / "resources.db").read_bytes()


async def test_saved_credential_cannot_be_reused_as_profile_metadata(hosted):
    _, portal, _ = hosted
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=portal), base_url=ORIGIN
    ) as client:
        profile = draft().model_dump(mode="json", exclude={"api_key"}) | {"api_key": KEY}
        assert (
            await client.post(BASE + "/profiles", headers=AUTH, json=profile)
        ).status_code == 200
        attempted = [
            {**profile, "expected_revision": 1, "selected_model": f"vendor/{KEY}", "api_key": None},
            {**profile, "expected_revision": 1, "selected_model": KEY, "api_key": REPLACEMENT},
            {
                **profile,
                "expected_revision": 1,
                "selected_model": KEY,
                "api_key": None,
                "clear_credential": True,
            },
            {**profile, "provider_name": KEY, "api_key": None},
        ]
        for payload in attempted:
            reply = await client.post(BASE + "/profiles", headers=AUTH, json=payload)
            assert reply.status_code == 422
            assert reply.json()["error"]["code"] == "MODEL_CREDENTIAL_IN_METADATA"
            assert KEY not in reply.text
        listed = await client.get(BASE + "/profiles", headers=AUTH)
        [saved] = listed.json()["data"]["profiles"]
        assert saved["revision"] == 1 and saved["selected_model"] == profile["selected_model"]
        assert KEY not in listed.text

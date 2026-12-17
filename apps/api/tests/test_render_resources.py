"""Hosted ingress regression checks. All provider network calls are blocked."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

import httpx
import pytest
from pydantic import SecretStr

from app.core.errors import DomainError
from app.main import create_app
from app.models.identity import AssignPermissionRequest, CreateAgentRequest
from app.models.provider_configuration import HostedIntegration
from app.provider_configuration.provisioning import configure_model_operator
from app.provider_configuration.render_resources import build_resources_deployment
from app.provider_configuration.service import ProviderConfigurationService
from app.provider_configuration.temporary_vault import TemporaryCredentialVault
from tests.test_provider_configuration import database_url, draft

ORIGIN = "https://resources-fixture.onrender.com"
BASE = "/api/resources/model-configuration"
OPERATOR = "mock-operator-" + "A" * 32
KEY = "test_fixture_service_key"
REPLACEMENT = "test_fixture_new_key"
AUTH = {"Authorization": "Bearer " + OPERATOR, "Origin": ORIGIN}


@pytest.fixture
def hosted(tmp_path, monkeypatch):
    async def reject_provider(*args, **kwargs):
        raise AssertionError("An unexpected external HTTP request was attempted")

    # ASGI clients used by the test have their own transport.
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", reject_provider)
    assets = tmp_path / "web"
    (assets / "assets").mkdir(parents=True)
    (assets / "index.html").write_text("<title>Jarvis Resources</title>", encoding="utf-8")
    core = create_app(database_url=database_url(tmp_path / "resources.db"))
    vault = TemporaryCredentialVault()
    try:
        yield core, build_resources_deployment(core, assets, ORIGIN, OPERATOR, vault), vault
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
            route, headers=AUTH, json={"repetitions": 2, "maximum_attempts": 20}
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
        }
        assert len(comparison["results"]) == 2
        reference, mixed = comparison["results"]
        assert reference["quality_percent"] == 100
        assert 0 < mixed["quality_percent"] < reference["quality_percent"]
        assert reference["successful_responses"] == mixed["successful_responses"] == 10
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

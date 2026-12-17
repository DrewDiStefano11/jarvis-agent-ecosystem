"""Hosted ingress regression checks. All provider network calls are blocked."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

import httpx
import pytest
from pydantic import SecretStr

from app.core.errors import DomainError
from app.main import create_app
from app.models.provider_configuration import HostedIntegration
from app.provider_configuration.render_resources import build_resources_deployment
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

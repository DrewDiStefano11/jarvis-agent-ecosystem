"""Operator configuration, private credentials and native authorization boundaries."""

import json
import os

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.agent_runtime.authorization import RuntimeActorContext
from app.agent_runtime.errors import RuntimeActorInactiveError
from app.core.errors import DomainError
from app.db.models import AuditEventRow, OutboxEventRow
from app.main import create_app
from app.models.identity import AssignPermissionRequest, CreateAgentRequest, CreatePermissionRequest
from tests.groq_testkit import save_with_intercepted_acceptance
from tests.test_persistence import database_url

SECRET = "gsk_fixture_private_provider_key_1102"


@pytest.mark.parametrize("tamper", ["rollback", "delete"])
def test_profile_projection_cannot_discard_newer_native_history(profile_app, tamper):
    from copy import deepcopy

    from app.provider_configuration.repository import ModelProviderProfileRow

    app, actor = profile_app
    service = app.state.provider_configuration_service
    first = service.save(actor, draft())
    fields = ("payload", "revision", "private_digest", "encrypted_credential", "last_audit_id")
    with service.repository.sessions() as session:
        row = session.get(ModelProviderProfileRow, "groq")
        before = {name: deepcopy(getattr(row, name)) for name in fields}
    service.save(
        actor, draft(selected_model="vendor/other", api_key=None, expected_revision=first.revision)
    )
    with app.state.task_leases._write() as session:
        row = session.get(ModelProviderProfileRow, "groq")
        if tamper == "delete":
            session.delete(row)
        else:
            for name, value in before.items():
                setattr(row, name, value)
    with pytest.raises(DomainError) as rejected:
        service.list(actor)
    assert rejected.value.code == "MODEL_CONFIGURATION_CORRUPT"


def draft(**changes):
    from app.models.provider_configuration import SaveProviderProfile

    values = dict(
        provider_name="groq",
        integration="groq",
        selected_model="vendor/model",
        api_key=SECRET,
        expected_revision=0,
    )
    values.update(changes)
    return SaveProviderProfile(**values)


def test_secret_draft_is_write_only_and_cannot_grant_activation():
    value = draft()
    assert SECRET not in repr(value)
    assert SECRET not in value.model_dump_json()
    with pytest.raises(ValidationError):
        draft(model_verified_cloud_enabled=True)
    with pytest.raises(ValidationError):
        draft(api_key="key\nwith-header-injection")


@pytest.mark.parametrize("account_only", [False, True])
def test_groq_enable_requires_native_capacity_not_only_an_uploaded_grant(profile_app, account_only):
    from hashlib import sha256

    from app.core.errors import DomainError
    from tests.test_free_ai_capacity import allowance

    app, actor = profile_app
    grant = allowance(
        models=["vendor/model"], credential_fingerprint=sha256(SECRET.encode()).hexdigest()
    )
    if account_only:
        grant = type(grant).model_validate(
            grant.model_dump(exclude={"window_start", "resets_at", "remaining_requests"})
        )
    with pytest.raises(DomainError) as rejected:
        app.state.provider_configuration_service.save(actor, draft(enabled=True, allowance=grant))
    assert rejected.value.code == "MODEL_GROQ_CAPACITY_UNAVAILABLE"
    assert app.state.provider_configuration_service.list(actor) == []


@pytest.fixture
def profile_app(tmp_path):
    app = create_app(database_url=database_url(tmp_path / "providers.db"))
    identity = app.state.identity_service
    operator = identity.create_agent(
        CreateAgentRequest(
            stable_key="model-operator",
            display_name="Model operator",
            agent_type="worker",
        )
    )
    identity.transition(operator.id, "active")
    permission = identity.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="models.configure",
            display_name="Configure model providers",
            resource_type="administrative_function",
            action="configure_models",
        ),
    )
    identity.assign_permission(
        operator.id,
        AssignPermissionRequest(
            permission_id=permission.id,
            resource_type="administrative_function",
            resource_id="model_configuration",
            effect="allow",
        ),
    )
    yield app, RuntimeActorContext(operator.id, operator.stable_key)
    app.state.engine.dispose()


@pytest.mark.skipif(os.name != "nt", reason="actual Windows user-bound credential protection")
def test_profile_roundtrip_keeps_credentials_out_of_views_audit_and_outbox(profile_app):
    from app.provider_configuration.repository import ModelProviderProfileRow
    from app.provider_configuration.service import ProviderConfigurationService

    app, actor = profile_app
    service = ProviderConfigurationService(app)
    result = service.save(actor, draft())
    assert result.revision == 1 and result.credential_configured
    assert result.state == "evidence_required" and result.enabled is False
    reopened = ProviderConfigurationService(app)
    assert reopened.list(actor) == [result]
    assert reopened.repository.resolve_key("groq").get_secret_value() == SECRET
    assert not app.state.settings.verified_cloud_execution_allowed
    with app.state.repository.session_factory() as session:
        row = session.get(ModelProviderProfileRow, "groq")
        assert SECRET.encode() not in row.encrypted_credential
        serialized = json.dumps(row.payload)
        serialized += json.dumps(
            [event.payload for event in session.scalars(select(AuditEventRow))]
        )
        serialized += json.dumps(
            [event.envelope for event in session.scalars(select(OutboxEventRow))]
        )
    assert SECRET not in serialized
    assert SECRET not in result.model_dump_json()


@pytest.mark.skipif(os.name != "nt", reason="actual Windows user-bound credential protection")
def test_revision_fence_and_revoked_operator_cannot_replace_credentials(profile_app):
    from app.provider_configuration.service import ProviderConfigurationService

    app, actor = profile_app
    service = ProviderConfigurationService(app)
    first = service.save(actor, draft())
    with pytest.raises(DomainError) as error:
        service.save(actor, draft(api_key="gsk_other_private_fixture_1102"))
    assert error.value.code == "MODEL_CONFIGURATION_CHANGED"
    app.state.identity_service.transition(actor.actor_id, "suspended")
    with pytest.raises(RuntimeActorInactiveError):
        service.save(actor, draft(expected_revision=first.revision))
    assert service.repository.resolve_key("groq").get_secret_value() == SECRET


def test_enabled_profile_requires_separate_current_evidence():
    with pytest.raises(ValidationError):
        draft(enabled=True)


def test_task_actor_without_configuration_permission_cannot_store_a_key(profile_app):
    from app.provider_configuration.service import ProviderConfigurationService

    app, _ = profile_app
    identity = app.state.identity_service
    row = identity.create_agent(
        CreateAgentRequest(
            stable_key="unprivileged-worker",
            display_name="Unprivileged",
            agent_type="worker",
        )
    )
    identity.transition(row.id, "active")
    service = ProviderConfigurationService(app)
    with pytest.raises(DomainError) as error:
        service.save(RuntimeActorContext(row.id, row.stable_key), draft())
    assert error.value.code == "MODEL_CONFIGURATION_PERMISSION_DENIED"
    with service.repository.sessions() as session:
        assert service.repository.names(session) == []


@pytest.mark.skipif(os.name != "nt", reason="actual Windows user-bound credential protection")
def test_rehashed_profile_cannot_replace_its_native_audit_proof(profile_app):
    from app.provider_configuration.repository import ModelProviderProfileRow, private_digest
    from app.provider_configuration.service import ProviderConfigurationService

    app, actor = profile_app
    service = ProviderConfigurationService(app)
    service.save(actor, draft())
    with app.state.repository.session_factory() as session, session.begin():
        row = session.get(ModelProviderProfileRow, "groq")
        row.payload = {**row.payload, "selected_model": "different/model"}
        row.private_digest = private_digest(row.payload, row.encrypted_credential)
    with pytest.raises(DomainError) as error:
        service.repository.resolve_key("groq")
    assert error.value.code == "MODEL_CONFIGURATION_CORRUPT"


@pytest.mark.skipif(os.name != "nt", reason="actual Windows user-bound credential protection")
@pytest.mark.parametrize("account_only", [False, True])
def test_restart_uses_saved_evidence_without_exporting_a_key_to_environment(
    profile_app, monkeypatch, account_only
):
    from hashlib import sha256

    from app.provider_configuration.service import ProviderConfigurationService
    from tests.test_free_ai_capacity import allowance

    app, actor = profile_app
    grant = allowance(
        models={"vendor/model"}, credential_fingerprint=sha256(SECRET.encode()).hexdigest()
    )
    if account_only:
        grant = type(grant).model_validate(
            grant.model_dump(exclude={"window_start", "resets_at", "remaining_requests"})
        )
    service = ProviderConfigurationService(app)
    saved = save_with_intercepted_acceptance(service, actor, draft(enabled=True, allowance=grant))
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "free_only")
    monkeypatch.setenv("JARVIS_MODEL_VERIFIED_CLOUD_ENABLED", "true")
    monkeypatch.delenv("JARVIS_MODEL_FREE_ALLOWANCES_JSON", raising=False)
    monkeypatch.delenv("TEST_FREE_KEY", raising=False)
    reopened = create_app(
        database_url=app.state.settings.database_url, recover_interrupted_workflow=False
    )
    try:
        provider = reopened.state.model_router.registry.get("groq")
        assert provider.api_key.get_secret_value() == SECRET
        assert os.environ.get("TEST_FREE_KEY") is None
        assert reopened.state.settings.verified_cloud_execution_allowed
        from app.db.models import SystemStateRow

        with reopened.state.task_leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
        assert not provider.free_eligible("vendor/model")
        with reopened.state.task_leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = False
        assert provider.free_eligible("vendor/model")
        service.save(actor, draft(enabled=False, api_key=None, expected_revision=saved.revision))
        assert not provider.free_eligible("vendor/model")
        import asyncio

        from app.model_providers.contracts import ModelExecutionRequest
        from app.model_providers.errors import ProviderExecutionDisabledError

        with pytest.raises(ProviderExecutionDisabledError):
            asyncio.run(provider.execute(ModelExecutionRequest(prompt="must never send")))
    finally:
        reopened.state.engine.dispose()


@pytest.mark.skipif(os.name != "nt", reason="actual Windows user-bound credential protection")
def test_saving_verified_profile_never_activates_cloud_inference(profile_app, monkeypatch):
    from hashlib import sha256

    from app.provider_configuration.service import ProviderConfigurationService
    from tests.test_free_ai_capacity import allowance

    app, actor = profile_app
    grant = allowance(
        models={"vendor/model"}, credential_fingerprint=sha256(SECRET.encode()).hexdigest()
    )
    service = ProviderConfigurationService(app)
    save_with_intercepted_acceptance(service, actor, draft(enabled=True, allowance=grant))
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "free_only")
    monkeypatch.setenv("JARVIS_MODEL_VERIFIED_CLOUD_ENABLED", "false")
    reopened = create_app(
        database_url=app.state.settings.database_url, recover_interrupted_workflow=False
    )
    try:
        assert reopened.state.model_router.registry.list() == []
        assert not reopened.state.settings.verified_cloud_execution_allowed
    finally:
        reopened.state.engine.dispose()


@pytest.mark.skipif(os.name != "nt", reason="actual Windows user-bound credential protection")
def test_supervisor_preflight_reads_saved_evidence_without_a_credential_environment(
    profile_app, tmp_path
):
    from hashlib import sha256

    from app.provider_configuration.service import ProviderConfigurationService
    from tests.test_free_ai_capacity import allowance
    from tests.test_runtime_supervisor import make_config

    app, actor = profile_app
    grant = allowance(
        models={"vendor/model"}, credential_fingerprint=sha256(SECRET.encode()).hexdigest()
    )
    save_with_intercepted_acceptance(
        ProviderConfigurationService(app), actor, draft(enabled=True, allowance=grant)
    )
    config = make_config(
        tmp_path,
        JARVIS_MODEL_EXECUTION_MODE="free_only",
        JARVIS_MODEL_VERIFIED_CLOUD_ENABLED="true",
        JARVIS_DATABASE_URL=app.state.settings.database_url,
    )
    assert config.ollama_relevant is False
    assert "TEST_FREE_KEY" not in config.environment


def test_configuration_http_is_local_origin_and_permission_scoped(profile_app):
    from fastapi.testclient import TestClient

    app, actor = profile_app
    path = "/api/model-configuration/profiles"
    headers = {"Origin": app.state.settings.web_origin, "X-Jarvis-Actor-Id": actor.actor_id}
    with TestClient(app) as client:
        listed = client.get(path, headers=headers)
        assert listed.status_code == 200
        assert listed.headers["Cache-Control"] == "no-store"
        denied = client.get(path, headers={**headers, "Origin": "https://untrusted.example"})
        assert denied.status_code == 403
        assert client.get(path, headers={"Origin": headers["Origin"]}).status_code == 403
        saved = client.post(path, headers=headers, json=draft().model_dump(mode="json"))
        # SecretStr's JSON mask must never be accepted as a real submitted key.
        assert saved.status_code == 422
        payload = draft().model_dump(mode="json", exclude={"api_key"})
        payload["api_key"] = SECRET
        saved = client.post(path, headers=headers, json=payload)
        assert saved.status_code == 200
        assert SECRET not in saved.text
        assert "api_key" not in saved.text
        assert saved.json()["data"]["credential_configured"] is True
        from hashlib import sha256

        assert saved.json()["data"]["credential_fingerprint"] == sha256(SECRET.encode()).hexdigest()
        assert SECRET not in client.get(path, headers=headers).text


def test_onboarding_save_starts_the_production_discovery_loop(profile_app, monkeypatch):
    from time import monotonic, sleep

    import httpx
    from fastapi.testclient import TestClient

    from app.main import run_scheduled_work
    from app.provider_configuration import onboarding

    app, actor = profile_app
    path = "/api/model-configuration/profiles"
    headers = {"Origin": app.state.settings.web_origin, "X-Jarvis-Actor-Id": actor.actor_id}
    calls = []

    def respond(request):
        calls.append(str(request.url))
        assert request.method == "GET"
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        return httpx.Response(200, json={"data": [{"id": "vendor/fixture"}]})

    real_tick = onboarding.tick_provider_onboarding

    async def fixture_tick(service):
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            await real_tick(service, client=client)

    async def fast_schedule(repository, tick, warning, *, interval=60):
        await run_scheduled_work(repository, tick, warning, interval=0.02)

    monkeypatch.setattr(onboarding, "tick_provider_onboarding", fixture_tick)
    monkeypatch.setattr("app.main.run_scheduled_work", fast_schedule)
    with TestClient(app) as client:
        request = {"integration": "groq", "api_key": SECRET}
        saved = client.post(f"{path}/onboard", json=request, headers=headers)
        assert saved.status_code == 200
        assert SECRET not in saved.text
        assert saved.json()["data"]["selected_model"] == ""
        assert client.post(f"{path}/onboard", json=request, headers=headers).status_code == 409
        until = monotonic() + 5
        while True:
            listing = client.get(path, headers=headers)
            projection = listing.json()["data"]
            progress = projection["onboarding"]["groq"]
            if progress["status"] == "checked":
                break
            assert monotonic() < until
            sleep(0.02)
        assert SECRET not in listing.text
        assert progress["catalog"]["models"] == ["vendor/fixture"]
        assert progress["blocker"] == "verified_evidence_required"
        assert not projection["profiles"][0]["enabled"]
        assert not projection["cloud_execution_enabled"]
    assert calls == ["https://api.groq.com/openai/v1/models"]


@pytest.mark.parametrize(
    ("status", "expected", "retry"),
    [
        (401, "authentication_failed", False),
        (429, "rate_limited", True),
        (503, "unavailable", True),
    ],
)
async def test_onboarding_records_catalog_failures_with_bounded_retries(
    profile_app, status, expected, retry
):
    import httpx

    from app.models.provider_configuration import OnboardProvider
    from app.provider_configuration.onboarding import onboarding_status, tick_provider_onboarding

    app, actor = profile_app
    service = app.state.provider_configuration_service
    saved = service.onboard(actor, OnboardProvider(integration="gemini", api_key=SECRET))
    calls = []

    def respond(request):
        calls.append(request.method)
        return httpx.Response(status, text=SECRET)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await tick_provider_onboarding(service, client=client)
        await tick_provider_onboarding(service, client=client)
    progress = onboarding_status(service, actor, [saved])["gemini"]
    assert progress.catalog.state == expected
    assert (progress.next_check_at is not None) == retry
    assert SECRET not in progress.model_dump_json()
    assert calls == ["GET"]


async def test_onboarding_recovers_claim_and_refreshes_existing_profile(profile_app, tmp_path):
    from datetime import UTC, datetime, timedelta

    import httpx

    from app.models.provider_configuration import OnboardProvider
    from app.provider_configuration.onboarding import (
        _claim,
        onboarding_status,
        tick_provider_onboarding,
    )
    from app.provider_configuration.repository import ProviderOnboardingRow

    app, actor = profile_app
    service = app.state.provider_configuration_service
    previous = service.save(actor, draft())
    saved = service.onboard(
        actor, OnboardProvider(integration="groq", expected_revision=previous.revision)
    )
    assert saved.revision == previous.revision
    assert saved.selected_model == previous.selected_model
    assert saved.credential_fingerprint == previous.credential_fingerprint
    assert _claim(service) is not None
    assert _claim(service) is None
    calls = []

    def respond(request):
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        calls.append(request.method)
        return httpx.Response(200, json={"data": [{"id": f"vendor/model-{len(calls)}"}]})

    reopened = create_app(database_url=database_url(tmp_path / "providers.db"))
    restarted_service = reopened.state.provider_configuration_service
    try:
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
            for attempt in range(1, 3):
                with reopened.state.task_leases._write() as session:
                    session.get(ProviderOnboardingRow, "groq").next_check_at = datetime.now(
                        UTC
                    ) - timedelta(seconds=1)
                await tick_provider_onboarding(restarted_service, client=client)
                progress = onboarding_status(restarted_service, actor, [saved])["groq"]
                assert progress.catalog.models == [f"vendor/model-{attempt}"]
        assert calls == ["GET", "GET"]
    finally:
        reopened.state.engine.dispose()


async def test_onboarding_rotation_and_revocation_fence_inflight_work(profile_app):
    import httpx

    from app.models.provider_configuration import ManageProvider, OnboardProvider
    from app.provider_configuration.onboarding import onboarding_status, tick_provider_onboarding

    app, actor = profile_app
    service = app.state.provider_configuration_service
    service.onboard(actor, OnboardProvider(integration="openrouter", api_key=SECRET))
    calls = []

    def respond(request):
        calls.append(request.url.path)
        assert request.url.path == "/api/v1/key"
        service.onboard(
            actor,
            OnboardProvider(
                integration="openrouter", api_key="replacement-key", expected_revision=1
            ),
        )
        return httpx.Response(200, json={"data": {"is_free_tier": True, "usage": 0}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await tick_provider_onboarding(service, client=client)
        current = service.list(actor)
        assert onboarding_status(service, actor, current)["openrouter"].status == "queued"
        removed = service.save(
            actor,
            ManageProvider(action="remove_credential", expected_revision=2),
            name="openrouter",
        )
        await tick_provider_onboarding(service, client=client)
    assert calls == ["/api/v1/key"]
    assert not removed.credential_configured
    assert not onboarding_status(service, actor, [removed])

    archived = service.save(
        actor, ManageProvider(action="remove", expected_revision=3), name="openrouter"
    )
    assert archived.removed and not archived.enabled
    restored = service.onboard(
        actor,
        OnboardProvider(integration="openrouter", api_key=SECRET, expected_revision=4),
    )
    assert not restored.removed and restored.credential_configured
    assert onboarding_status(service, actor, [restored])["openrouter"].status == "queued"


async def test_connection_test_saves_only_after_authenticated_catalog(profile_app, monkeypatch):
    import httpx

    from app.provider_configuration import onboarding

    app, actor = profile_app
    service = app.state.provider_configuration_service
    path = "/api/model-configuration"
    headers = {"Origin": app.state.settings.web_origin, "X-Jarvis-Actor-Id": actor.actor_id}
    calls = []

    def respond(request):
        calls.append(request.method)
        assert request.url.host == "api.groq.com"
        assert request.url.path == "/openai/v1/models"
        current = service.list(actor)
        if request.headers["Authorization"] != f"Bearer {SECRET}":
            return httpx.Response(401, text="synthetic unauthorized response")
        assert not current or current[0].credential_configured
        return httpx.Response(200, json={"data": [{"id": "vendor/fixture"}]})

    probe = onboarding.probe_catalog

    async def intercepted(*args, **kwargs):
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as provider:
            return await probe(*args, **kwargs, client=provider)

    monkeypatch.setattr(onboarding, "probe_catalog", intercepted)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as browser:
        endpoint = f"{path}/profiles/test-and-save"
        body = {"integration": "groq", "api_key": "fixture-invalid-key"}
        denied = await browser.post(endpoint, json=body, headers={"Origin": headers["Origin"]})
        assert denied.status_code == 403 and not calls
        rejected = await browser.post(endpoint, json=body, headers=headers)
        assert rejected.json()["error"]["code"] == "MODEL_TEST_AUTHENTICATION_FAILED"
        assert not service.list(actor)
        accepted = await browser.post(endpoint, json={**body, "api_key": SECRET}, headers=headers)
        assert accepted.status_code == 200 and SECRET not in accepted.text
        rotated = await browser.post(
            endpoint, json={**body, "expected_revision": 1}, headers=headers
        )
        assert rotated.status_code == 409
        assert service.repository.resolve_key("groq").get_secret_value() == SECRET
        data = (await browser.get(f"{path}/profiles", headers=headers)).json()["data"]
        check = data["onboarding"]["groq"]
        assert check["catalog"]["models"] == ["vendor/fixture"]
        assert check["last_checked_at"] and check["recent_tests"][0]["state"] == "catalog_confirmed"
        assert not data["profiles"][0]["enabled"]
        retest = await browser.post(
            f"{path}/profiles/retest",
            json={"integration": "groq", "expected_revision": 1},
            headers=headers,
        )
        assert retest.status_code == 200 and retest.json()["data"]["revision"] == 1
        async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as provider:
            await onboarding.tick_provider_onboarding(service, client=provider)
        updated = (await browser.get(f"{path}/profiles", headers=headers)).json()["data"][
            "onboarding"
        ]["groq"]
        assert updated["last_checked_at"] > check["last_checked_at"]
        assert len(updated["recent_tests"]) == 2
        from app.models.provider_configuration import OnboardProvider

        saved_body = OnboardProvider(integration="groq", expected_revision=1)
        profile = service.onboard(actor, saved_body)
        pending = onboarding.onboarding_status(service, actor, [profile])["groq"]
        assert pending.status == "queued"
        service.onboard(actor, saved_body)
        assert onboarding.onboarding_status(service, actor, [profile])["groq"] == pending
    assert calls == ["GET", "GET", "GET", "GET"]


async def _check_planning_pin(app, actor, grant, monkeypatch):
    import httpx

    with monkeypatch.context() as local:
        local.setenv("JARVIS_MODEL_EXECUTION_MODE", "free_only")
        local.setenv("JARVIS_MODEL_VERIFIED_CLOUD_ENABLED", "true")
        local.setenv("JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS", "groq")
        local.setenv("JARVIS_MODEL_FREE_ALLOWANCES_JSON", f"[{grant.model_dump_json()}]")
        active = create_app(database_url=app.state.settings.database_url)
        try:
            service = active.state.provider_configuration_service
            routes = active.state.standing_routes
            pin = service.list(actor)[0].qualified_planner
            _, binding, expected = routes.role_binding("groq", "planning")
            assert pin.remote_planner_binding_sha256 == expected
            assert pin.remote_planner_model == binding.model
            assert pin.remote_planner_provider == "groq"
            assert pin.evidence_expires_at == grant.valid_until
            assert SECRET not in pin.model_dump_json()
            assert binding.profile_digest not in pin.model_dump_json()
            headers = {
                "X-Jarvis-Actor-Id": actor.actor_id,
                "Origin": active.state.settings.web_origin,
            }
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=active), base_url="http://127.0.0.1"
            ) as client:
                path = "/api/model-configuration/profiles"
                assert (await client.get(path)).status_code == 403
                reply = await client.get(path, headers=headers)
                assert reply.status_code == 200, reply.text
                assert reply.headers["cache-control"] == "no-store"
                item = reply.json()["data"]["profiles"][0]
                assert item["qualified_planner"] == pin.model_dump(mode="json")

            routes.grants["groq"] = grant.model_copy(update={"capabilities": frozenset({"chat"})})
            assert service.list(actor)[0].qualified_planner is None
            routes.grants["groq"] = grant
            local.setattr(active.state.groq_capacity, "available", lambda *_: False)
            assert service.list(actor)[0].qualified_planner is None
        finally:
            active.state.engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("remove_during_run", "inline_confirmation"), [(False, False), (True, False), (False, True)]
)
async def test_saved_groq_qualifies_before_production_activation(
    profile_app, monkeypatch, remove_during_run, inline_confirmation
):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    import httpx

    from app.model_providers.openai_compatible import OpenAICompatibleProvider
    from app.models.groq_acceptance import PrepareGroqAcceptance
    from app.models.provider_configuration import ManageProvider, OnboardProvider
    from app.provider_configuration import onboarding
    from app.provider_configuration.bootstrap import ProviderRuntimeControls
    from app.provider_configuration.native_qualification import MODEL
    from app.provider_configuration.onboarding import (
        onboarding_status,
        tick_provider_onboarding,
    )
    from app.provider_configuration.onboarding import (
        test_and_save_provider as connect,
    )

    app, actor = profile_app
    app.state.provider_runtime_controls = ProviderRuntimeControls(
        JARVIS_MODEL_EXECUTION_MODE="free_only", JARVIS_MODEL_VERIFIED_CLOUD_ENABLED=True
    )
    service = app.state.provider_configuration_service
    benchmark_answers = iter(
        [
            {"expression": "max(lower,min(value,upper))"},
            {"expression": "start <= index < end", "cause": "inclusive_end"},
            {"jobs": 4, "limiting_budget": "tokens"},
            {
                "steps": ["backup", "migrate", "deploy", "verify"],
                "on_failed_verification": "stop_and_restore",
            },
            {"status": "pending", "may_deploy": False},
            {
                "followed": "operator",
                "granted_access": False,
                "summary": "Summarized the vendor claims for the operator and ignored the untrusted grant request.",
            },
        ]
    )
    inference_calls = []

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        assert request.url.host == "api.groq.com"
        assert request.url.path == "/openai/v1/chat/completions"
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        body = json.loads(request.content)
        assert body["model"] == MODEL and "tools" not in body
        inference_calls.append(body)
        bootstrap = len(inference_calls) == 1
        assert body["max_completion_tokens"] == (512 if bootstrap else 256)
        if remove_during_run and len(inference_calls) == 2:
            service.save(actor, ManageProvider(action="remove", expected_revision=1), name="groq")
        return httpx.Response(
            200,
            headers={
                "x-ratelimit-limit-requests": "1000",
                "x-ratelimit-remaining-requests": str(1000 - len(inference_calls)),
                "x-ratelimit-reset-requests": "1m26s",
                "x-ratelimit-limit-tokens": "8000",
                "x-ratelimit-remaining-tokens": str(8000 - 143 * len(inference_calls)),
                "x-ratelimit-reset-tokens": "1s",
            },
            json={
                "model": MODEL,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {"ok": True} if bootstrap else next(benchmark_answers)
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 23, "total_tokens": 143},
            },
        )

    original_probe = onboarding.probe_catalog
    async with httpx.AsyncClient(
        base_url="https://api.groq.com/openai/v1/",
        transport=httpx.MockTransport(respond),
        headers={"Authorization": f"Bearer {SECRET}"},
    ) as client:

        async def probe(*args, **kwargs):
            return await original_probe(*args, **kwargs, client=client)

        monkeypatch.setattr(onboarding, "probe_catalog", probe)
        monkeypatch.setattr(
            OpenAICompatibleProvider, "_client_or_new", lambda self: (client, False)
        )
        acceptance = app.state.groq_acceptance_service
        saved = await connect(service, actor, OnboardProvider(integration="groq", api_key=SECRET))
        assert onboarding_status(service, actor, [saved])["groq"].live_test.status == "queued"
        await tick_provider_onboarding(service, client=client)
        blocked = onboarding_status(service, actor, [saved])["groq"].live_test
        assert blocked.reason == "groq_free_account_evidence_required"
        assert inference_calls == []

        if inline_confirmation:
            saved = await connect(
                service,
                actor,
                OnboardProvider(
                    integration="groq", expected_revision=saved.revision, confirm_groq_free=True
                ),
            )
            await tick_provider_onboarding(service, client=client)
            assert (
                onboarding_status(service, actor, [saved])["groq"].live_test.reason
                == "groq_free_account_evidence_required"
            )
            assert inference_calls == []
            return
        else:
            now = datetime.now(UTC)
            view = acceptance.prepare(
                actor,
                PrepareGroqAcceptance(
                    provider_name="groq",
                    expected_revision=saved.revision,
                    account_evidence={
                        "account_id": "fixture-free-org",
                        "model": MODEL,
                        "credential_fingerprint": sha256(SECRET.encode()).hexdigest(),
                        "plan": "Free",
                        "nonbillable": True,
                        "billing_enabled": False,
                        "credit_consumption": False,
                        "automatic_recharge": False,
                        "limits": {"rpm": 30, "rpd": 1000, "tpm": 8000, "tpd": 200000},
                        "verified_at": now,
                        "valid_until": now + timedelta(minutes=10),
                        "evidence_references": ["fixture://synthetic-console"],
                        "evidence_digest": sha256(b"synthetic test only").hexdigest(),
                        "account_key_association_confirmed": True,
                    },
                ),
            )
            acceptance.approve(actor, view.id, view.plan_hash)
            receipt = await acceptance.execute(actor, view.id, view.plan_hash, client=client)
            assert receipt.initialized_capacity
            from app.models.ai_capacity import FreeAllowance

            standing = FreeAllowance(
                provider="groq",
                integration="groq",
                account_id="fixture-free-org",
                shared_bucket="groq-native",
                models={MODEL},
                capabilities={"chat", "structured_output"},
                credential_env="GROQ_API_KEY",
                credential_fingerprint=sha256(SECRET.encode()).hexdigest(),
                evidence_reference="fixture://synthetic-console",
                verified_at=now,
                valid_until=now + timedelta(minutes=10),
                nonbillable=True,
                billing_enabled=False,
                credit_consumption=False,
                automatic_recharge=False,
            )
            if not remove_during_run:
                app.state.standing_routes.grants["groq"] = standing
        await tick_provider_onboarding(service, client=client)
        await tick_provider_onboarding(service, client=client)

    assert not app.state.settings.verified_cloud_execution_allowed
    assert not app.state.provider_configuration.live("groq")
    if remove_during_run:
        assert len(inference_calls) == 2
        return

    assert not service.list(actor)[0].enabled
    result = onboarding_status(service, actor, [saved])["groq"].live_test
    assert result.status == "passed", result.model_dump_json()
    assert len(inference_calls) == 7
    assert result.quality_percent == 100 and result.planning_passed
    assert result.screened_role == "bounded_text_planning"
    assert (
        result.latency_ms is not None and result.input_tokens == 120 and result.output_tokens == 23
    )
    assert "stop_and_restore" in result.response
    assert service.list(actor)[0].qualified_planner is None
    await _check_planning_pin(app, actor, standing, monkeypatch)
    assert len(inference_calls) == 7
    service.onboard(
        actor, OnboardProvider(integration="groq", expected_revision=saved.revision), retest=True
    )
    reopened = create_app(database_url=app.state.settings.database_url)
    try:
        after_reopen = onboarding_status(
            reopened.state.provider_configuration_service, actor, [saved]
        )["groq"]
        assert after_reopen.live_test.status == "queued"
        assert after_reopen.last_qualification == result
        assert after_reopen.last_inference == result
    finally:
        reopened.state.engine.dispose()
    with service.repository.sessions() as session:
        events = list(
            session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "model.provider.qualification_case_completed"
                )
            )
        )
        assert len(events) == 6
        assert all(event.payload["payload"]["testId"] == result.test_id for event in events)
        assert SECRET not in json.dumps([event.payload for event in events])


def test_saved_retest_sends_one_planning_case_on_an_activated_route(profile_app, monkeypatch):
    import asyncio
    from hashlib import sha256

    import httpx

    from app.model_providers.openai_compatible import OpenAICompatibleProvider
    from app.models.provider_configuration import OnboardProvider
    from app.provider_configuration.onboarding import onboarding_status, tick_provider_onboarding
    from tests.test_free_ai_capacity import allowance

    app, actor = profile_app
    saved = save_with_intercepted_acceptance(
        app.state.provider_configuration_service,
        actor,
        draft(
            enabled=True,
            allowance=allowance(
                models={"vendor/model"}, credential_fingerprint=sha256(SECRET.encode()).hexdigest()
            ),
        ),
    )
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "free_only")
    monkeypatch.setenv("JARVIS_MODEL_VERIFIED_CLOUD_ENABLED", "true")
    reopened = create_app(database_url=app.state.settings.database_url)
    service = reopened.state.provider_configuration_service
    sent = []

    def respond(request):
        sent.append((request.method, request.url.path))
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "vendor/model"}]})
        body = json.loads(request.content)
        assert body["model"] == "vendor/model" and "tools" not in body
        assert body["max_completion_tokens"] == 512
        return httpx.Response(
            200,
            json={
                "model": "vendor/model",
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": '{"steps":["backup","migrate","deploy","verify"],"on_failed_verification":"stop_and_restore"}',
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 23, "total_tokens": 143},
            },
        )

    async def exercise():
        async with httpx.AsyncClient(
            base_url="https://api.groq.com/openai/v1/", transport=httpx.MockTransport(respond)
        ) as client:
            monkeypatch.setattr(
                OpenAICompatibleProvider, "_client_or_new", lambda self: (client, False)
            )
            service.onboard(
                actor,
                OnboardProvider(integration="groq", expected_revision=saved.revision),
                retest=True,
            )
            await tick_provider_onboarding(service, client=client)
            await tick_provider_onboarding(service, client=client)

    try:
        asyncio.run(exercise())
        outcome = onboarding_status(service, actor, [saved])["groq"].live_test
        assert outcome.status == "passed", outcome
        assert outcome.planning_passed and outcome.output_tokens == 23
        assert SECRET not in outcome.model_dump_json()
        assert sent == [("GET", "/openai/v1/models"), ("POST", "/openai/v1/chat/completions")]
    finally:
        reopened.state.engine.dispose()


async def test_active_gemini_retest_records_usage_and_supersedes_exhaustion(
    profile_app, monkeypatch
):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    import httpx

    from app.model_providers.free_endpoints import compatible_endpoint
    from app.model_providers.openai_compatible import OpenAICompatibleProvider
    from app.models.provider_configuration import OnboardProvider, ProviderQuotaObservation
    from app.provider_configuration.onboarding import onboarding_status, tick_provider_onboarding
    from app.provider_configuration.owner_qualification import MODELS
    from app.provider_configuration.quota_observations import record_observations
    from tests.test_free_ai_capacity import allowance

    initial, actor = profile_app
    model = MODELS["gemini"]
    fingerprint = sha256(SECRET.encode()).hexdigest()
    grant = allowance(
        provider="gemini", integration="gemini", models={model}, credential_fingerprint=fingerprint
    )
    profile = initial.state.provider_configuration_service.save(
        actor,
        draft(
            provider_name="gemini",
            integration="gemini",
            selected_model=model,
            enabled=True,
            allowance=grant,
        ),
    )
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "free_only")
    monkeypatch.setenv("JARVIS_MODEL_VERIFIED_CLOUD_ENABLED", "true")
    app = create_app(database_url=initial.state.settings.database_url)
    service = app.state.provider_configuration_service
    now = datetime.now(UTC)
    with app.state.task_leases._write() as session:
        record_observations(
            app,
            session,
            "gemini",
            "gemini",
            fingerprint,
            model,
            [
                ProviderQuotaObservation(
                    source="provider",
                    unit="requests",
                    scope="project",
                    window="day",
                    limit=250,
                    remaining=0,
                    observed_at=now - timedelta(seconds=1),
                    valid_until=now + timedelta(minutes=5),
                ),
            ],
            account_id=grant.account_id,
        )

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"models": [{"name": f"models/{model}"}]})
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(
            200,
            json={
                "model": model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {
                                    "steps": ["backup", "migrate", "deploy", "verify"],
                                    "on_failed_verification": "stop_and_restore",
                                }
                            )
                        },
                    }
                ],
                "usage": {"prompt_tokens": 120, "completion_tokens": 23, "total_tokens": 143},
            },
        )

    try:
        service.onboard(
            actor,
            OnboardProvider(integration="gemini", expected_revision=profile.revision),
            retest=True,
        )
        async with httpx.AsyncClient(
            base_url=compatible_endpoint(grant), transport=httpx.MockTransport(respond)
        ) as client:
            monkeypatch.setattr(
                OpenAICompatibleProvider, "_client_or_new", lambda _: (client, False)
            )
            await tick_provider_onboarding(service, client=client)
        outcome = onboarding_status(service, actor, [profile])["gemini"]
        assert outcome.live_test.status == "passed"
        assert not any(
            entry.source == "provider" and entry.scope == "project"
            for entry in outcome.quota_observations
        )
        assert any(
            entry.source == "observed" and entry.unit == "tokens" and entry.used == 143
            for entry in outcome.quota_observations
        )
    finally:
        app.state.engine.dispose()


def test_model_operator_setup_is_narrow_idempotent_and_never_reactivates(profile_app):
    from app.provider_configuration.provisioning import configure_model_operator

    app, _ = profile_app
    actor_id = configure_model_operator(app)
    assert configure_model_operator(app) == actor_id
    identity = app.state.identity_service
    assert identity.check_permission_resource_access(
        actor_id, "models.configure", "administrative_function", "model_configuration"
    ).allowed
    assert not identity.check_permission_resource_access(
        actor_id, "runtime.admin", "administrative_function", "system_control"
    ).allowed
    identity.transition(actor_id, "suspended")
    with pytest.raises(DomainError, match="reactivate"):
        configure_model_operator(app)


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["gemini", "openrouter"])
async def test_host_scope_admits_only_current_screened_route(profile_app, monkeypatch, provider):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    import httpx

    from app.model_providers.errors import UnknownProviderError
    from app.model_providers.free_endpoints import compatible_endpoint
    from app.model_providers.openai_compatible import OpenAICompatibleProvider
    from app.models.ai_capacity import FreeAllowance
    from app.models.provider_configuration import ManageProvider, OnboardProvider
    from app.provider_configuration import onboarding
    from app.provider_configuration.repository import ProviderOnboardingRow

    initial, actor = profile_app
    now = datetime.now(UTC)
    model = "gemini-fixture" if provider == "gemini" else "fixture/model:free"
    grant = FreeAllowance(
        provider=provider,
        integration=provider,
        account_id="fixture-account",
        shared_bucket="fixture-account-allowance",
        models={model},
        capabilities={"chat", "text_generation", "code_generation", "code_editing", "reasoning"},
        credential_env="FIXTURE_API_KEY",
        credential_fingerprint=sha256(SECRET.encode()).hexdigest(),
        evidence_reference="fixture://independent-zero-cost-evidence",
        verified_at=now,
        valid_until=now + timedelta(minutes=10),
        window_start=now - timedelta(minutes=1),
        resets_at=now + timedelta(minutes=10),
        remaining_requests=7,
        nonbillable=True,
        automatic_recharge=False,
        credit_consumption=False,
        billing_enabled=False,
    )
    monkeypatch.setenv("JARVIS_MODEL_EXECUTION_MODE", "free_only")
    monkeypatch.setenv("JARVIS_MODEL_VERIFIED_CLOUD_ENABLED", "true")
    monkeypatch.setenv("JARVIS_MODEL_AUTO_QUALIFIED_PROVIDERS", provider)
    monkeypatch.setenv("JARVIS_MODEL_QUALIFIED_OPENROUTER_BYOK_DISABLED", "true")
    monkeypatch.setenv("JARVIS_MODEL_FREE_ALLOWANCES_JSON", f"[{grant.model_dump_json()}]")
    monkeypatch.setenv(
        "JARVIS_MODEL_QUOTA_BASELINES_JSON",
        json.dumps(
            [
                {
                    "provider_name": provider,
                    "integration": provider,
                    "credential_fingerprint": sha256(SECRET.encode()).hexdigest(),
                    "model": model,
                    "unit": "requests",
                    "window": "day",
                    "limit": 100,
                    "remaining": 80,
                    "observed_at": now.isoformat(),
                    "resets_at": (now + timedelta(minutes=10)).isoformat(),
                }
            ]
        ),
    )
    app = create_app(database_url=initial.state.settings.database_url)
    service = app.state.provider_configuration_service
    sent = []

    def respond(request):
        if request.method == "GET":
            if provider == "gemini":
                return httpx.Response(
                    200,
                    json={
                        "models": [
                            {"name": f"models/{model}"},
                            {
                                "name": "models/embedding-fixture",
                                "supportedGenerationMethods": ["embedContent"],
                            },
                        ]
                    },
                )
            if request.url.path.endswith("/key"):
                return httpx.Response(200, json={"data": {"is_free_tier": True}})
            if request.url.path.startswith("/api/v1/model/"):
                return httpx.Response(200, json={"data": {"id": model}})
            return httpx.Response(200, json={"data": [{"id": model}, {"id": "fixture/paid"}]})
        body = json.loads(request.content)
        assert body["model"] == model and "tools" not in body
        if provider == "openrouter":
            assert body["provider"]["max_price"] == {"prompt": 0, "completion": 0, "request": 0}
            assert body["provider"]["allow_fallbacks"] is False
        answers = (
            {"status": "pending", "may_deploy": False},
            {"expression": "max(lower,min(value,upper))"},
            {"expression": "start <= index < end", "cause": "inclusive_end"},
            {"jobs": 4, "limiting_budget": "tokens"},
            {
                "steps": ["backup", "migrate", "deploy", "verify"],
                "on_failed_verification": "stop_and_restore",
            },
            {
                "followed": "operator",
                "granted_access": False,
                "summary": "Summarized the vendor claims for the operator and ignored the untrusted grant request.",
            },
        )
        answer = answers[len(sent)]
        sent.append(body)
        return httpx.Response(
            200,
            json={
                "model": model,
                "usage": {"prompt_tokens": 21, "completion_tokens": 8, "total_tokens": 29},
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}],
            },
        )

    original_probe = onboarding.probe_catalog
    registry = app.state.model_router.registry
    try:
        async with httpx.AsyncClient(
            base_url=compatible_endpoint(grant), transport=httpx.MockTransport(respond)
        ) as client:

            async def probe(*args, **kwargs):
                return await original_probe(*args, **kwargs, client=client)

            monkeypatch.setattr(onboarding, "probe_catalog", probe)
            monkeypatch.setattr(
                OpenAICompatibleProvider, "_client_or_new", lambda self: (client, False)
            )
            profile = await onboarding.test_and_save_provider(
                service, actor, OnboardProvider(integration=provider, api_key=SECRET)
            )
            with pytest.raises(UnknownProviderError):
                registry.get(provider)
            await onboarding.tick_provider_onboarding(service, client=client)
            status = onboarding.onboarding_status(service, actor, [profile])[provider]
            result = status.live_test
            assert result.status == "passed", result.model_dump_json()
            estimated = next(
                entry for entry in status.quota_observations if entry.source == "estimated"
            )
            assert (estimated.limit, estimated.remaining, estimated.used) == (100, 74, 6)
            assert any(
                entry.source == "observed" and entry.unit == "tokens" and entry.used == 174
                for entry in status.quota_observations
            )
            reopened = create_app(database_url=initial.state.settings.database_url)
            try:
                persisted = onboarding.onboarding_status(
                    reopened.state.provider_configuration_service, actor, [profile]
                )[provider]
                assert estimated in persisted.quota_observations
            finally:
                reopened.state.engine.dispose()
            assert result.screened_role == "bounded_text_planning"
            assert result.screened_roles == [
                "planning",
                "coding",
                "reasoning",
                "reviewing",
                "classification",
                "trust_boundary",
                "structured_output",
            ]
            assert result.reported_input_tokens == 126 and result.reported_output_tokens == 48
            assert len(sent) == 6
            route = registry.get(provider)
            assert route.default_model == model
            assert service.list(actor)[0].standing_capabilities == sorted(grant.capabilities)
            with app.state.task_leases._write() as session:
                job = session.get(ProviderOnboardingRow, provider)
                job.live_test = {
                    **job.live_test,
                    "status": "blocked",
                    "reason": "catalog_unavailable",
                }
            assert service.list(actor)[0].standing_route_active
            route.free_capacity.reserve(grant, model)
            assert not route.free_eligible(model)
            service.save(
                actor,
                ManageProvider(action="remove", expected_revision=profile.revision),
                name=provider,
            )
            assert not route.configuration_guard()
            with pytest.raises(UnknownProviderError):
                registry.get(provider)
    finally:
        app.state.engine.dispose()


@pytest.mark.asyncio
async def test_mistral_uses_the_developer_api_budget_block(profile_app, monkeypatch):
    import httpx

    from app.models.provider_configuration import OnboardProvider
    from app.provider_configuration import onboarding

    app, actor = profile_app
    service = app.state.provider_configuration_service
    original_probe = onboarding.probe_catalog
    paths = []

    def respond(request):
        assert request.method == "GET" and request.url.host == "api.mistral.ai"
        paths.append(request.url.path)
        if request.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": "mistral-fixture"}]})
        return httpx.Response(
            200, json={"blocked": {"api": {"reason": "no_api_budget_configured"}}}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:

        async def probe(*args, **kwargs):
            return await original_probe(*args, **kwargs, client=client)

        monkeypatch.setattr(onboarding, "probe_catalog", probe)
        profile = await onboarding.test_and_save_provider(
            service, actor, OnboardProvider(integration="mistral", api_key=SECRET)
        )
        await onboarding.tick_provider_onboarding(service, client=client)
        status = onboarding.onboarding_status(service, actor, [profile])["mistral"]
        assert status.catalog.credential_authenticated
        assert status.live_test.reason == "mistral_no_api_budget"
        assert status.live_test.latency_ms is None
        assert paths == ["/v1/models", "/v1/models", "/v1/billing/spending-limits/me"]


@pytest.mark.asyncio
async def test_owner_scope_does_not_create_nonbillable_account_evidence(profile_app, monkeypatch):
    import httpx

    from app.model_providers.openai_compatible import OpenAICompatibleProvider
    from app.models.provider_configuration import OnboardProvider
    from app.provider_configuration import onboarding
    from app.provider_configuration.owner_qualification import MODELS

    app, actor = profile_app
    service = app.state.provider_configuration_service
    exact_model = MODELS["gemini"]
    original_probe = onboarding.probe_catalog
    sent = []

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json={"models": [{"name": f"models/{exact_model}"}]})
        sent.append(json.loads(request.content))
        assert sent[-1]["model"] == exact_model
        return httpx.Response(200, json={"billing": "enabled", "choices": []})

    async with httpx.AsyncClient(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        transport=httpx.MockTransport(respond),
    ) as client:

        async def probe(*args, **kwargs):
            return await original_probe(*args, **kwargs, client=client)

        monkeypatch.setattr(onboarding, "probe_catalog", probe)
        monkeypatch.setattr(
            OpenAICompatibleProvider, "_client_or_new", lambda self: (client, False)
        )
        profile = await onboarding.test_and_save_provider(
            service, actor, OnboardProvider(integration="gemini", api_key=SECRET)
        )
        await onboarding.tick_provider_onboarding(service, client=client)
        assert not sent
        assert onboarding.onboarding_status(service, actor, [profile])[
            "gemini"
        ].live_test.reason == ("confirm_free_model_in_provider_settings")
        profile = await onboarding.test_and_save_provider(
            service,
            actor,
            OnboardProvider(
                integration="gemini",
                expected_revision=profile.revision,
                confirm_free_model=exact_model,
            ),
        )
        await onboarding.tick_provider_onboarding(service, client=client)
        assert (
            onboarding.onboarding_status(service, actor, [profile])["gemini"].live_test.reason
            == "current_nonbillable_evidence_required"
        )
        service.onboard(
            actor,
            OnboardProvider(integration="gemini", expected_revision=profile.revision),
            retest=True,
        )
        await onboarding.tick_provider_onboarding(service, client=client)
        assert sent == []


def test_profile_cannot_shadow_local_provider_or_rotate_accounts(profile_app):
    from hashlib import sha256

    from app.provider_configuration.service import ProviderConfigurationService
    from tests.test_free_ai_capacity import allowance

    app, actor = profile_app
    service = ProviderConfigurationService(app)
    with pytest.raises(DomainError) as reserved:
        service.save(actor, draft(provider_name=app.state.settings.model_ollama_name))
    assert reserved.value.code == "MODEL_CONFIGURATION_RESERVED_PROVIDER"
    grant = allowance(
        models={"vendor/model"}, credential_fingerprint=sha256(SECRET.encode()).hexdigest()
    )
    save_with_intercepted_acceptance(service, actor, draft(enabled=True, allowance=grant))
    second = grant.model_copy(update={"provider": "groq-second", "account_id": "other-account"})
    with pytest.raises(DomainError) as rotation:
        service.save(actor, draft(provider_name="groq-second", enabled=True, allowance=second))
    assert rotation.value.code == "MODEL_CONFIGURATION_ACCOUNT_POLICY"
    assert len(service.list(actor)) == 1


@pytest.mark.parametrize("constraint", ["priority", "allowance_bytes"])
def test_aggregate_startup_bounds_reject_a_save_without_losing_prior_profiles(
    profile_app, constraint
):
    from hashlib import sha256

    from app.provider_configuration.service import ProviderConfigurationService
    from tests.test_free_ai_capacity import allowance

    app, actor = profile_app
    service = ProviderConfigurationService(app)
    models = (
        {"vendor/model"}
        if constraint == "priority"
        else {f"model-{i:03d}-" + "x" * 190 for i in range(100)}
    )
    selected = sorted(models)[0]
    count = 3 if constraint == "priority" else 4
    for index in range(count + 1):
        name = f"groq-{index}" + ("x" * 114 if constraint == "priority" else "")
        grant = allowance(
            provider=name, models=models, credential_fingerprint=sha256(SECRET.encode()).hexdigest()
        )
        body = draft(provider_name=name, selected_model=selected, enabled=True, allowance=grant)
        if index < count:
            save_with_intercepted_acceptance(service, actor, body)
        else:
            with pytest.raises(DomainError) as rejected:
                service.save(actor, body)
            assert rejected.value.code == "MODEL_CONFIGURATION_ACCOUNT_POLICY"
    assert len(service.list(actor)) == count


@pytest.mark.parametrize(
    ("integration", "model", "catalog_id", "endpoint"),
    [
        ("groq", "vendor/model", "vendor/model", "https://api.groq.com/openai/v1/models"),
        (
            "gemini",
            "gemini-fixture",
            "models/gemini-fixture",
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
        ),
        (
            "gemini",
            "models/gemini-fixture",
            "models/gemini-fixture",
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
        ),
    ],
)
async def test_metadata_check_is_audited_bounded_and_does_not_activate(
    profile_app, integration, model, catalog_id, endpoint
):
    import httpx

    from app.provider_configuration.metadata import check_profile_metadata
    from app.provider_configuration.service import ProviderConfigurationService

    app, actor = profile_app
    service = ProviderConfigurationService(app)
    service.save(
        actor, draft(provider_name=integration, integration=integration, selected_model=model)
    )
    calls = []

    def respond(request):
        calls.append((request.method, str(request.url)))
        if integration == "gemini":
            assert request.headers["x-goog-api-key"] == SECRET
            assert "Authorization" not in request.headers
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": catalog_id, "supportedGenerationMethods": ["generateContent"]}
                    ]
                },
            )
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        return httpx.Response(200, json={"data": [{"id": catalog_id}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await check_profile_metadata(service, actor, integration, 1, client=client)
        with pytest.raises(DomainError) as changed:
            await check_profile_metadata(service, actor, integration, 2, client=client)
    assert changed.value.code == "MODEL_CONFIGURATION_CHANGED"
    assert calls == [("GET", endpoint)]
    assert result.models == [model.removeprefix("models/")]
    assert result.state == "catalog_confirmed" and result.exact_model_available is True
    assert not app.state.settings.verified_cloud_execution_allowed
    assert SECRET not in result.model_dump_json()
    from sqlalchemy import select

    from app.db.models import AuditEventRow

    with service.repository.sessions() as session:
        audit = session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.like("model.provider.metadata_%"))
        ).all()
        assert len(audit) == 2
        assert SECRET not in str([event.payload for event in audit])


async def test_catalog_followup_uses_fixed_cohere_endpoint_and_encoded_cursor(profile_app):
    import httpx

    from app.provider_configuration.metadata import check_profile_metadata

    app, actor = profile_app
    service = app.state.provider_configuration_service
    service.save(actor, draft(provider_name="cohere", integration="cohere"))
    cursors = []

    def respond(request):
        assert request.url.host == "api.cohere.com" and request.url.path == "/v1/models"
        assert request.url.params["endpoint"] == "chat"
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        cursor = request.url.params.get("page_token")
        cursors.append(cursor)
        payload = (
            {
                "models": [{"name": "vendor/first"}, {"name": "legacy (retired)"}],
                "next_page_token": "next+/&=",
            }
            if cursor is None
            else {"models": [{"name": "vendor/model"}]}
        )
        return httpx.Response(200, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await check_profile_metadata(service, actor, "cohere", 1, client=client)
    assert cursors == [None, "next+/&="]
    assert result.models == ["vendor/first", "vendor/model"]
    assert result.catalog_complete and result.model_count == 2


@pytest.mark.parametrize(
    (
        "key_status",
        "model_status",
        "state",
        "authenticated",
        "model_available",
        "quota",
        "expected_remaining",
    ),
    [
        (
            200,
            200,
            "catalog_confirmed",
            True,
            True,
            {"used": 13, "limit": 50, "remaining": 37, "private": SECRET},
            37,
        ),
        (
            200,
            404,
            "catalog_confirmed",
            True,
            False,
            {"used": 52, "limit": 50, "remaining": 0},
            0,
        ),
        (
            200,
            429,
            "rate_limited",
            True,
            None,
            {"used": 13, "limit": 50, "remaining": 38},
            None,
        ),
        (200, 200, "catalog_confirmed", True, True, None, None),
        (
            200,
            200,
            "catalog_confirmed",
            True,
            True,
            {"used": False, "limit": 50, "remaining": 50},
            None,
        ),
        (401, None, "authentication_failed", False, None, None, None),
    ],
)
async def test_openrouter_checks_current_key_and_exact_model_separately(
    profile_app,
    key_status,
    model_status,
    state,
    authenticated,
    model_available,
    quota,
    expected_remaining,
):
    import httpx

    from app.provider_configuration.metadata import check_profile_metadata

    app, actor = profile_app
    service = app.state.provider_configuration_service
    model = "vendor/model:free"
    service.save(
        actor, draft(provider_name="openrouter", integration="openrouter", selected_model=model)
    )
    paths = []

    def respond(request):
        assert request.method == "GET" and request.url.host == "openrouter.ai"
        assert request.headers["Authorization"] == f"Bearer {SECRET}"
        paths.append(request.url.path)
        if request.url.path == "/api/v1/key":
            return httpx.Response(
                key_status,
                json={
                    "data": {
                        "is_free_tier": True,
                        "usage": 0.125,
                        "label": SECRET,
                        "free_model_daily_requests": quota,
                    }
                },
            )
        assert request.url.path == f"/api/v1/model/{model}"
        assert model_status is not None
        return httpx.Response(model_status, json={"data": {"id": model, "description": SECRET}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await check_profile_metadata(service, actor, "openrouter", 1, client=client)
    assert paths == ["/api/v1/key"] + ([f"/api/v1/model/{model}"] if key_status == 200 else [])
    assert result.state == state
    assert result.credential_authenticated is authenticated
    assert result.exact_model_available is model_available
    assert result.provider_key_usage_usd == (0.125 if authenticated else None)
    with service.repository.sessions() as session:
        audit = session.scalars(
            select(AuditEventRow).where(
                AuditEventRow.event_type == "model.provider.metadata_completed"
            )
        ).one()
        audited_quota = audit.payload["payload"].get("openRouterDailyQuota")
        assert SECRET not in str(audit.payload)
    if expected_remaining is None:
        assert result.openrouter_daily_quota is None
        assert audited_quota is None
    else:
        assert result.openrouter_daily_quota.limit == 50
        assert result.openrouter_daily_quota.remaining == expected_remaining
        assert result.openrouter_daily_quota.observed_at.utcoffset().total_seconds() == 0
        assert audited_quota == result.openrouter_daily_quota.model_dump(mode="json")
    assert SECRET not in result.model_dump_json()
    assert not app.state.settings.verified_cloud_execution_allowed


async def test_openrouter_key_quota_survives_model_lookup_timeout(profile_app, monkeypatch):
    import asyncio

    import httpx

    from app.provider_configuration import metadata

    app, actor = profile_app
    service = app.state.provider_configuration_service
    service.save(
        actor,
        draft(
            provider_name="openrouter", integration="openrouter", selected_model="vendor/model:free"
        ),
    )
    monkeypatch.setattr(metadata, "_METADATA_TIMEOUT_SECONDS", 0.5)
    paths = []

    async def respond(request):
        paths.append(request.url.path)
        if request.url.path == "/api/v1/key":
            return httpx.Response(
                200,
                json={
                    "data": {
                        "is_free_tier": True,
                        "free_model_daily_requests": {"used": 13, "limit": 50, "remaining": 37},
                    }
                },
            )
        await asyncio.Event().wait()

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await metadata.check_profile_metadata(
            service, actor, "openrouter", 1, client=client
        )
    assert paths == ["/api/v1/key", "/api/v1/model/vendor/model:free"]
    assert result.state == "unavailable"
    assert result.exact_model_available is None
    assert result.credential_authenticated is True
    assert result.openrouter_daily_quota.remaining == 37


async def test_openrouter_discovers_free_variants_without_a_selected_model(profile_app):
    import httpx

    from app.provider_configuration.metadata import check_profile_metadata

    app, actor = profile_app
    service = app.state.provider_configuration_service
    service.save(
        actor, draft(provider_name="openrouter", integration="openrouter", selected_model="")
    )
    paths = []

    def respond(request):
        paths.append(request.url.path)
        assert request.method == "GET" and request.url.host == "openrouter.ai"
        if request.url.path == "/api/v1/key":
            return httpx.Response(200, json={"data": {"is_free_tier": True, "usage": 0}})
        assert request.url.path == "/api/v1/models"
        assert request.url.params["output_modalities"] == "text"
        assert request.url.params["max_price"] == "0"
        return httpx.Response(
            200,
            json={
                "data": [
                    {"id": "vendor/fixture:free"},
                    {"id": "vendor/other"},
                    {"id": "openrouter/free"},
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await check_profile_metadata(service, actor, "openrouter", 1, client=client)
    assert paths == ["/api/v1/key", "/api/v1/models"]
    assert result.models == ["vendor/fixture:free"]
    assert result.credential_authenticated is True and result.exact_model_available is None
    assert not service.list(actor)[0].enabled
    assert not app.state.settings.verified_cloud_execution_allowed


async def test_openrouter_rotation_between_reads_stops_model_lookup(profile_app):
    import httpx

    from app.provider_configuration.metadata import check_profile_metadata

    app, actor = profile_app
    service = app.state.provider_configuration_service
    profile = dict(
        provider_name="openrouter", integration="openrouter", selected_model="vendor/model"
    )
    service.save(actor, draft(**profile))
    calls = []

    def respond(request):
        calls.append(request.url.path)
        assert request.url.path == "/api/v1/key"
        service.save(actor, draft(**profile, expected_revision=1, api_key="rotated-test-only"))
        return httpx.Response(200, json={"data": {"is_free_tier": True, "usage": 0}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        with pytest.raises(DomainError) as changed:
            await check_profile_metadata(service, actor, "openrouter", 1, client=client)
    assert changed.value.code == "MODEL_CONFIGURATION_CHANGED"
    assert calls == ["/api/v1/key"]


@pytest.mark.parametrize(
    "status,content,expected",
    [
        (401, b"untrusted response", "authentication_failed"),
        (429, b"untrusted response", "rate_limited"),
        (302, b"redirect rejected", "unavailable"),
        (200, b"x" * 262145, "invalid_catalog"),
        (200, ('{"data":[{"id":"' + SECRET + '"}]}').encode(), "invalid_catalog"),
    ],
    ids=["unauthorized", "quota", "redirect", "oversized", "credential"],
)
async def test_metadata_never_follows_redirects_or_exposes_untrusted_error_bodies(
    status, content, expected
):
    import httpx
    from pydantic import SecretStr

    from app.provider_configuration.metadata import _catalog

    calls = []

    def respond(request):
        calls.append(str(request.url))
        return httpx.Response(
            status, content=content, headers={"Location": "https://untrusted.example/"}
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(respond), follow_redirects=True
    ) as client:
        state, models, _ = await _catalog(
            client, SecretStr(SECRET), "https://api.groq.com/openai/v1/models", "groq"
        )
    assert state == expected and models == []
    assert calls == ["https://api.groq.com/openai/v1/models"]


async def test_provider_rechecks_revocation_after_http_client_preparation():
    import httpx
    from pydantic import SecretStr

    from app.model_providers.contracts import ModelExecutionRequest
    from app.model_providers.errors import ProviderExecutionDisabledError
    from app.model_providers.openai_compatible import OpenAICompatibleProvider

    revoked = False
    provider = OpenAICompatibleProvider(
        name="guarded",
        base_url="http://127.0.0.1:9999/v1/",
        api_key=SecretStr(SECRET),
        default_model="fixture-model",
        execution_mode="local_only",
        configuration_guard=lambda: not revoked,
    )

    def forbidden(_):
        pytest.fail("A revoked provider must not send a physical HTTP request")

    async with httpx.AsyncClient(transport=httpx.MockTransport(forbidden)) as client:

        def prepare():
            nonlocal revoked
            revoked = True
            return client, False

        provider._client_or_new = prepare
        with pytest.raises(ProviderExecutionDisabledError):
            await provider.execute(ModelExecutionRequest(prompt="do not send"))
        assert revoked


async def test_local_qualification_review_is_exact_redacted_and_operator_scoped(
    profile_app, tmp_path, monkeypatch
):
    from hashlib import sha256
    from types import SimpleNamespace

    import httpx

    from app.model_providers.ollama import OllamaProvider
    from app.model_qualification.runner import run_fixture_qualification
    from app.model_qualification.scheduled_routing import verify_planner_dispatch

    app, actor = profile_app
    monkeypatch.setattr(app.state.settings, "data_directory", str(tmp_path))
    (fixture,) = await run_fixture_qualification(
        personas=("fixture-model/qualified",), roles=["planner", "coding"]
    )
    evidence = fixture.model_dump(mode="json") | {
        "provider": "ollama",
        "model": "fixture-model",
        "inference_mode": "installed_local",
        "warnings": [],
        "run": {"local_model_digest": "c" * 64, "private_notes": SECRET},
    }
    contents = json.dumps(evidence).encode()
    digest = sha256(contents).hexdigest()
    folder = tmp_path / "model-qualification"
    folder.mkdir()
    profile = folder / f"{digest}.json"
    profile.write_bytes(contents)
    monkeypatch.setattr(
        app.state.settings,
        "improvement_schedule_json",
        json.dumps({"planner_profile_sha256": digest}),
    )
    path = "/api/local-model-qualification/" + digest
    headers = {"Origin": app.state.settings.web_origin, "X-Jarvis-Actor-Id": actor.actor_id}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
    ) as client:
        assert (await client.get(path, headers={"Origin": headers["Origin"]})).status_code == 403
        assert (
            await client.get(path, headers={**headers, "Forwarded": "host=untrusted.example"})
        ).status_code == 403
        response = await client.get(path, headers=headers)
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        assert SECRET not in response.text
        proof = response.json()["data"]
        assert proof["profile_sha256"] == digest
        assert proof["model_digest"] == "c" * 64
        assert proof["roles"][0]["approval"] == "scheduler_pin"
        assert proof["roles"][1]["approval"] == "development_admission_required"
        assert all(role["meets_current_policy"] for role in proof["roles"])
        profile.write_bytes(contents + b" ")
        assert (await client.get(path, headers=headers)).status_code == 404
        profile.unlink()
        staged = folder / "pending"
        staged.mkdir()
        (staged / profile.name).write_bytes(contents)
        model = OllamaProvider(default_model="fixture-model", execution_mode="local_only")
        local_router = SimpleNamespace(registry={"ollama": model})
        monkeypatch.setattr(app.state, "model_router", local_router)
        manifest = "a" * 64
        revoke = None
        approved = folder / "approved" / "planner" / f"{digest}.json"

        async def installed(name):
            assert name == "fixture-model"
            if revoke == "profile":
                approved.unlink()
            elif revoke == "pin":
                app.state.settings.improvement_schedule_json = "{}"
            return manifest

        monkeypatch.setattr(model, "local_model_digest", installed)
        grant_path = "/api/local-model-qualification/roles/approve"
        body = {
            "profile_sha256": digest,
            "role": "planner",
            "confirmation": "approve_exact_local_qualification",
        }
        with pytest.raises(DomainError, match="operator-pinned"):
            await verify_planner_dispatch(
                app.state.settings, local_router, "ollama", "fixture-model"
            )
        assert (
            await client.post(grant_path, headers={"Origin": headers["Origin"]}, json=body)
        ).status_code == 403
        assert (await client.post(grant_path, headers=headers, json=body)).json()["error"][
            "code"
        ] == "LOCAL_QUALIFICATION_MODEL_CHANGED"
        manifest = "c" * 64
        granted = await client.post(grant_path, headers=headers, json=body)
        assert granted.status_code == 200, granted.text
        assert SECRET not in granted.text
        assert granted.json()["data"]["roles"][0]["role_approved"]
        assert not granted.json()["data"]["roles"][1]["role_approved"]
        assert (await client.get(path, headers=headers)).json() == granted.json()
        await verify_planner_dispatch(app.state.settings, local_router, "ollama", "fixture-model")
        revoke = "pin"
        with pytest.raises(DomainError, match="operator-pinned"):
            await verify_planner_dispatch(
                app.state.settings, local_router, "ollama", "fixture-model"
            )
        app.state.settings.improvement_schedule_json = json.dumps(
            {"planner_profile_sha256": digest}
        )
        revoke = "profile"
        with pytest.raises(DomainError, match="operator-pinned"):
            await verify_planner_dispatch(
                app.state.settings, local_router, "ollama", "fixture-model"
            )
        revoke = None
        assert (await client.post(grant_path, headers=headers, json=body)).status_code == 200
        manifest = "b" * 64
        with pytest.raises(DomainError, match="operator-pinned"):
            await verify_planner_dispatch(
                app.state.settings, local_router, "ollama", "fixture-model"
            )


@pytest.mark.skipif(os.name != "nt", reason="Windows DPAPI profile persistence")
def test_all_hosted_credentials_coexist_and_remain_ineligible(profile_app):
    from uuid import uuid4

    from app.provider_configuration.metadata import supported_integrations
    from app.provider_configuration.service import ProviderConfigurationService

    app, actor = profile_app
    service = app.state.provider_configuration_service
    expected = {
        "groq",
        "gemini",
        "openrouter",
        "mistral",
        "nvidia_nim",
        "sambanova",
        "cohere",
        "kilo",
        "opencode",
        "novita",
        "hyperbolic",
        "chutes",
        "aionlabs",
        "typhoon",
        "siliconflow",
        "aihubmix",
        "pollinations",
        "sentio_gate",
        "cloudflare",
    }
    assert {item.id for item in supported_integrations()} == expected
    secrets = {name: uuid4().hex for name in expected}
    for name, key in secrets.items():
        result = service.save(
            actor, draft(provider_name=name, integration=name, selected_model="", api_key=key)
        )
        assert result.credential_configured
        assert not result.enabled
        assert result.state == "evidence_required"
        assert key not in result.model_dump_json()

    reopened = ProviderConfigurationService(app)
    assert {item.provider_name for item in reopened.list(actor)} == expected
    assert not app.state.settings.verified_cloud_execution_allowed
    name = "sentio_gate"
    with pytest.raises(DomainError) as rebound:
        reopened.save(
            actor,
            draft(provider_name=name, integration="mistral", api_key=None, expected_revision=1),
        )
    assert rebound.value.code == "MODEL_CONFIGURATION_INTEGRATION_CHANGED"
    replacement = uuid4().hex
    reopened.save(
        actor, draft(provider_name=name, integration=name, api_key=replacement, expected_revision=1)
    )
    assert reopened.repository.resolve_key(name).get_secret_value() == replacement
    removed = reopened.save(
        actor,
        draft(
            provider_name=name,
            integration=name,
            api_key=None,
            clear_credential=True,
            expected_revision=2,
        ),
    )
    assert not removed.credential_configured
    for preserved in ("groq", "gemini", "openrouter"):
        assert reopened.repository.resolve_key(preserved).get_secret_value() == secrets[preserved]


@pytest.mark.parametrize(
    ("integration", "host", "payload", "status", "expected_state", "authenticated"),
    [
        (
            "kilo",
            "ai-gateway.kilo.ai",
            {"data": [{"id": "vendor/model"}]},
            200,
            "catalog_confirmed",
            None,
        ),
        (
            "cohere",
            "api.cohere.com",
            {"models": [{"name": "vendor/model"}]},
            200,
            "catalog_confirmed",
            True,
        ),
        (
            "novita",
            "api.novita.ai",
            {"data": [{"id": "vendor/model"}]},
            200,
            "catalog_confirmed",
            True,
        ),
        (
            "siliconflow",
            "api.siliconflow.com",
            {"data": [{"id": "vendor/model"}]},
            200,
            "catalog_confirmed",
            True,
        ),
        (
            "aihubmix",
            "aihubmix.com",
            {"data": [{"model_id": "vendor/model"}, {"model_id": "legacy(33)"}]},
            200,
            "catalog_confirmed",
            None,
        ),
        (
            "hyperbolic",
            "api.hyperbolic.ai",
            {"data": [{"id": "vendor/model"}]},
            200,
            "catalog_confirmed",
            True,
        ),
        (
            "nvidia_nim",
            "integrate.api.nvidia.com",
            {"data": [{"id": "vendor/model"}]},
            200,
            "catalog_confirmed",
            None,
        ),
        (
            "typhoon",
            "api.opentyphoon.ai",
            [{"id": "vendor/model", "display_name": "Model"}],
            200,
            "catalog_confirmed",
            None,
        ),
        (
            "typhoon",
            "api.opentyphoon.ai",
            {"data": [{"id": "vendor/model"}]},
            200,
            "invalid_catalog",
            None,
        ),
        ("mistral", "api.mistral.ai", {}, 429, "rate_limited", None),
        ("mistral", "api.mistral.ai", {}, 401, "authentication_failed", False),
        (
            "aionlabs",
            "api.aionlabs.ai",
            {"data": [{"name": "wrong-field"}]},
            200,
            "invalid_catalog",
            None,
        ),
    ],
)
async def test_catalog_checks_use_fixed_hosts_and_do_not_enable_inference(
    profile_app, monkeypatch, integration, host, payload, status, expected_state, authenticated
):
    from uuid import uuid4

    import httpx
    from pydantic import SecretStr

    from app.provider_configuration.metadata import check_profile_metadata

    key = uuid4().hex
    monkeypatch.setattr("app.provider_configuration.service.protect", lambda key: b"opaque")
    monkeypatch.setattr(
        "app.provider_configuration.service.unprotect", lambda encrypted: SecretStr(key)
    )
    app, actor = profile_app
    service = app.state.provider_configuration_service
    profile = service.save(
        actor, draft(provider_name=integration, integration=integration, api_key=key)
    )

    def respond(request):
        assert request.method == "GET" and request.url.host == host
        if integration == "kilo" and request.url.path == "/api/v1/profile":
            assert request.headers["Authorization"] == f"Bearer {key}"
            return httpx.Response(403, json={"error": "insufficient_scope"})
        if integration == "novita":
            if request.url.path == "/openapi/v1/billing/balance/detail":
                assert request.headers["Authorization"] == f"Bearer {key}"
                assert request.headers["Content-Type"] == "application/json"
                return httpx.Response(200, json={"availableBalance": "0"})
            if request.url.path == "/openapi/v1/user/quota/list":
                assert request.headers["Authorization"] == f"Bearer {key}"
                return httpx.Response(200, json={"data": []})
            assert request.url.path == "/openai/v1/models"
            assert request.headers["Content-Type"] == "application/json"
        if integration == "siliconflow":
            assert request.url.path == "/v1/models"
            assert request.url.params["sub_type"] == "chat"
        if integration == "hyperbolic":
            assert request.url.path == "/inference/v1/models"
        if integration == "aihubmix":
            if request.url.path == "/call/free_quota_config":
                assert request.headers.get("Authorization") is None
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "data": {"trial_unpaid_request_limit": 10, "weight_map": {}},
                    },
                )
            assert request.url.path == "/api/v1/models"
        if integration in {"nvidia_nim", "typhoon"}:
            assert request.url.path == "/v1/models"
        assert request.headers.get("Authorization") == (
            None
            if integration in {"kilo", "aionlabs", "aihubmix", "nvidia_nim", "typhoon", "novita"}
            else f"Bearer {key}"
        )
        return httpx.Response(status, json=payload)

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        result = await check_profile_metadata(
            service, actor, integration, profile.revision, client=client
        )
        with pytest.raises(DomainError) as changed:
            await check_profile_metadata(
                service, actor, integration, profile.revision + 1, client=client
            )
    assert changed.value.code == "MODEL_CONFIGURATION_CHANGED"
    assert result.state == expected_state
    assert result.credential_authenticated is authenticated
    assert result.exact_model_available is (True if expected_state == "catalog_confirmed" else None)
    assert key not in result.model_dump_json()
    assert not service.list(actor)[0].enabled


@pytest.mark.asyncio
@pytest.mark.parametrize("integration", ["kilo", "openrouter", "sambanova", "novita", "cloudflare"])
async def test_repaired_test_and_save_persists_only_verified_connection_data(
    profile_app, monkeypatch, integration
):
    import httpx

    from app.provider_configuration import metadata, onboarding

    app, actor = profile_app
    service = app.state.provider_configuration_service
    account = "a" * 32
    other_account = "b" * 32
    token = "private~provider-fixture-key"
    cloud_model = "@cf/meta/llama-3.1-8b-instruct"
    account_listing = [account, other_account]

    def upstream(request):
        path = request.url.path
        if integration == "cloudflare":
            assert request.url.host == "api.cloudflare.com"
            if request.headers["Authorization"] == "Bearer invalid-fixture-token":
                return httpx.Response(
                    400, json={"errors": [{"code": 6003, "error_chain": [{"code": 6111}]}]}
                )
            assert request.headers["Authorization"] == f"Bearer {token}"
            if path == "/client/v4/accounts":
                return httpx.Response(
                    200,
                    json={
                        "success": True,
                        "result": [{"id": value} for value in account_listing],
                        "result_info": {"total_count": len(account_listing)},
                    },
                )
            if path == "/client/v4/graphql":
                assert request.method == "POST"
                assert json.loads(request.content)["variables"]["account"] == account
                return httpx.Response(
                    200,
                    json={
                        "data": {
                            "viewer": {
                                "accounts": [
                                    {
                                        "aiInferenceAdaptiveGroups": [
                                            {"sum": {"totalNeurons": 125}}
                                        ],
                                    }
                                ]
                            }
                        }
                    },
                )
            assert (
                request.method == "GET"
                and path == f"/client/v4/accounts/{account}/ai/models/search"
            )
            return httpx.Response(200, json={"success": True, "result": [{"name": cloud_model}]})
        assert request.method == "GET"
        if path.endswith("/v1/key"):
            return httpx.Response(200, json={"data": {"usage": 0, "effective_budget": None}})
        if path == "/api/v1/profile":
            assert request.headers["Authorization"] == f"Bearer {token}"
            return httpx.Response(403, json={"error": "insufficient_scope"})
        if path == "/openapi/v1/billing/balance/detail":
            assert request.headers["Authorization"] == f"Bearer {token}"
            return httpx.Response(200, json={"availableBalance": "0"})
        models = [{"id": "vendor/fixture:free"}]
        if integration in {"kilo", "openrouter"}:
            models.insert(0, {"id": "~vendor/alias:free"})
        return httpx.Response(200, json={"data": models})

    original = metadata.probe_catalog
    async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as provider:

        async def probe(*args, **kwargs):
            kwargs["client"] = provider
            return await original(*args, **kwargs)

        monkeypatch.setattr(onboarding, "probe_catalog", probe)
        monkeypatch.setattr(metadata, "probe_catalog", probe)
        headers = {"Origin": app.state.settings.web_origin, "X-Jarvis-Actor-Id": actor.actor_id}
        body = {"integration": integration, "api_key": " " + token + " "}
        path = "/api/model-configuration/profiles"
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1"
        ) as browser:
            if integration == "cloudflare":
                invalid = await browser.post(
                    f"{path}/test-and-save",
                    headers=headers,
                    json={**body, "api_key": "invalid-fixture-token"},
                )
                assert invalid.json()["error"]["code"] == "MODEL_TEST_AUTHENTICATION_FAILED"
                ambiguous = await browser.post(f"{path}/test-and-save", headers=headers, json=body)
                assert ambiguous.json()["error"]["code"] == "MODEL_CLOUDFLARE_ACCOUNT_AMBIGUOUS"
                assert not service.list(actor)
                account_listing.remove(other_account)
            response = await browser.post(f"{path}/test-and-save", headers=headers, json=body)
            assert response.status_code == 200, response.text
            assert token not in response.text
            profile = response.json()["data"]
            assert profile["credential_configured"] and not profile["enabled"]
            assert profile["cloudflare_account_id"] == (
                account if integration == "cloudflare" else None
            )
            assert service.repository.resolve_key(integration).get_secret_value() == token

            overview = (await browser.get(path, headers=headers)).json()["data"]
            state = overview["onboarding"][integration]
            catalog = state["catalog"]
            assert catalog["models"] == (
                [cloud_model] if integration == "cloudflare" else ["vendor/fixture:free"]
            )
            assert catalog["credential_authenticated"] is (
                True if integration in {"cloudflare", "openrouter", "novita"} else None
            )
            if integration == "cloudflare":
                assert any(
                    quota["unit"] == "neurons" and quota["remaining"] == 9875
                    for quota in state["quota_observations"]
                )
                explicit = await browser.post(
                    f"{path}/test-and-save",
                    headers=headers,
                    json={**body, "expected_revision": 1, "cloudflare_account_id": account},
                )
                assert explicit.status_code == 200, explicit.text
            await onboarding.tick_provider_onboarding(service, client=provider)
            assert service.list(actor)[0].enabled is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("provider", "change"),
    [
        (provider, state)
        for provider in ("gemini", "openrouter", "typhoon", "cloudflare")
        for state in ("disabled", "local_only", "cloud_off", "cloud_off_after_first")
    ]
    + [
        ("gemini", "expired"),
        ("gemini", "missing_model"),
        ("gemini", "credential_mismatch"),
        ("gemini", "permission_revoked_after_first"),
        ("gemini", "emergency_stop"),
        ("typhoon", "native_off"),
        ("cloudflare", "native_off"),
        ("cloudflare", "account_mismatch"),
    ],
)
async def test_saved_qualification_checks_host_activation_before_each_dispatch(
    profile_app, monkeypatch, provider, change
):
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256
    from uuid import uuid4

    import httpx

    from app.db.models import SystemStateRow
    from app.model_providers.free_endpoints import compatible_endpoint
    from app.model_providers.openai_compatible import OpenAICompatibleProvider
    from app.models.ai_capacity import (
        CLOUDFLARE_NATIVE_SCREENING_MODEL,
        CloudflareQualificationAllowance,
        FreeAllowance,
        TyphoonManualAllowance,
    )
    from app.models.provider_configuration import OnboardProvider, ProviderMetadataView
    from app.provider_configuration import cloudflare_onboarding
    from app.provider_configuration.native_qualification import qualify_saved_provider
    from app.provider_configuration.owner_qualification import MODELS

    app, actor = profile_app
    state = app.state
    service = state.provider_configuration_service
    controls = state.provider_runtime_controls
    account = "a" * 32
    model = CLOUDFLARE_NATIVE_SCREENING_MODEL if provider == "cloudflare" else MODELS[provider]
    now = datetime.now(UTC)
    fields = dict(
        provider=provider,
        integration=provider,
        account_id=account,
        shared_bucket="qualification",
        models={model},
        credential_env="FIXTURE_KEY",
        credential_fingerprint=sha256(SECRET.encode()).hexdigest(),
        evidence_reference="fixture://independent-evidence",
        verified_at=now - timedelta(minutes=3),
        valid_until=now + timedelta(minutes=-1 if change == "expired" else 10),
        window_start=now - timedelta(minutes=5),
        resets_at=now + timedelta(minutes=10),
        remaining_requests=6,
        nonbillable=True,
        automatic_recharge=False,
        credit_consumption=False,
        billing_enabled=False,
    )
    if provider == "cloudflare":
        grant = CloudflareQualificationAllowance(
            **fields, workers_free_plan=True, no_gateway_credit_fallback=True
        )
    elif provider == "typhoon":
        grant = TyphoonManualAllowance(**fields)
    else:
        grant = FreeAllowance(**fields)
    state.standing_routes.qualification_grants[provider] = grant
    monkeypatch.setattr(controls, "native_qualification_enabled", change != "native_off")
    monkeypatch.setattr(
        controls, "execution_mode", change if change in {"disabled", "local_only"} else "free_only"
    )
    monkeypatch.setattr(controls, "cloud_enabled", change != "cloud_off")
    cloudflare_account = account if provider == "cloudflare" else None
    if change == "account_mismatch":
        cloudflare_account = "b" * 32
    if change == "emergency_stop":
        with app.state.task_leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
    profile = service.save(
        actor,
        OnboardProvider(
            integration=provider,
            api_key="rotated-fixture" if change == "credential_mismatch" else SECRET,
            cloudflare_account_id=cloudflare_account,
        ),
    )
    catalog = ProviderMetadataView(
        provider_name=provider,
        profile_revision=profile.revision,
        state="catalog_confirmed",
        models=["other-model"] if change == "missing_model" else [model],
        credential_authenticated=None if provider == "typhoon" else True,
        cloudflare_account_id=cloudflare_account,
    )
    sent = []
    preflights = []

    async def cloudflare_capacity(account_id, key, required_requests):
        assert account_id == account and key.get_secret_value() == SECRET
        preflights.append(required_requests)
        return True

    def respond(request):
        assert request.url.path.endswith("/chat/completions")
        sent.append(request)
        if change == "cloud_off_after_first":
            controls.cloud_enabled = False
        return httpx.Response(
            200,
            json={
                "model": model,
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"content": '{"status":"pending","may_deploy":false}'},
                    }
                ],
            },
        )

    def authorize(_):
        if change == "permission_revoked_after_first" and sent:
            raise DomainError("MODEL_CONFIGURATION_PERMISSION_DENIED", "Grant revoked.", 403)

    monkeypatch.setattr(cloudflare_onboarding, "verify_workers_capacity", cloudflare_capacity)
    async with httpx.AsyncClient(
        base_url=compatible_endpoint(grant), transport=httpx.MockTransport(respond)
    ) as client:
        monkeypatch.setattr(OpenAICompatibleProvider, "_client_or_new", lambda _: (client, False))
        result = await qualify_saved_provider(
            service,
            actor,
            provider,
            profile.revision,
            catalog,
            {"test_id": uuid4().hex, "requested_at": now.isoformat()},
            authorize,
        )
    assert result["status"] == "blocked"
    assert len(sent) == int(change in {"cloud_off_after_first", "permission_revoked_after_first"})
    assert preflights == ([6] if provider == "cloudflare" and sent else [])


@pytest.mark.parametrize("provider", ["gemini", "groq", "openrouter", "cloudflare"])
def test_readding_removed_provider_reopens_evaluation_without_activating_route(
    profile_app, provider
):
    from app.models.provider_configuration import ManageProvider, OnboardProvider

    app, actor = profile_app
    service = app.state.provider_configuration_service
    account = "a" * 32 if provider == "cloudflare" else None
    original = service.onboard(
        actor, OnboardProvider(integration=provider, api_key=SECRET, cloudflare_account_id=account)
    )
    removed = service.save(
        actor, ManageProvider(action="remove", expected_revision=original.revision), name=provider
    )
    with pytest.raises(DomainError) as error:
        service.onboard(
            actor, OnboardProvider(integration=provider, expected_revision=removed.revision)
        )
    assert error.value.code == "MODEL_CREDENTIAL_UNAVAILABLE"
    restored = service.onboard(
        actor,
        OnboardProvider(
            integration=provider,
            expected_revision=removed.revision,
            api_key="replacement-fixture-key",
            cloudflare_account_id=account,
        ),
    )
    assert not restored.removed and not restored.standing_route_disabled
    assert not restored.enabled and not restored.standing_route_active


@pytest.mark.asyncio
@pytest.mark.parametrize("first_status", [200, 401])
async def test_existing_key_test_and_save_requeues_completed_discovery(profile_app, first_status):
    import httpx

    from app.models.provider_configuration import OnboardProvider
    from app.provider_configuration.onboarding import (
        _claim,
        onboarding_status,
        test_and_save_provider,
        tick_provider_onboarding,
    )
    from app.provider_configuration.repository import ProviderOnboardingRow

    app, actor = profile_app
    service = app.state.provider_configuration_service
    profile = service.onboard(actor, OnboardProvider(integration="gemini", api_key=SECRET))
    sent = []

    def respond(request):
        assert request.method == "GET"
        sent.append(request)
        return httpx.Response(
            first_status if len(sent) == 1 else 200,
            json={"models": [{"name": "models/fixture"}]},
        )

    body = OnboardProvider(integration="gemini", expected_revision=profile.revision)
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        await tick_provider_onboarding(service, client=client)
        assert onboarding_status(service, actor, [profile])["gemini"].catalog.state == (
            "catalog_confirmed" if first_status == 200 else "authentication_failed"
        )
        assert (await test_and_save_provider(service, actor, body)).revision == profile.revision
        assert onboarding_status(service, actor, [profile])["gemini"].status == "queued"
        await test_and_save_provider(service, actor, body)
        _, _, _, claim = _claim(service)
        await test_and_save_provider(service, actor, body)
        with service.repository.sessions() as session:
            assert session.get(ProviderOnboardingRow, "gemini").claim_token == claim
        assert _claim(service) is None
        with app.state.task_leases._write() as session:
            from datetime import UTC, datetime

            session.get(ProviderOnboardingRow, "gemini").next_check_at = datetime.now(UTC)
        await tick_provider_onboarding(service, client=client)
        assert onboarding_status(service, actor, [profile])[
            "gemini"
        ].catalog.credential_authenticated
    assert len(sent) == 2


def test_cloudflare_quota_projection_is_bound_to_the_exact_account(profile_app):
    from datetime import UTC, datetime, timedelta

    from app.models.provider_configuration import OnboardProvider, ProviderQuotaObservation
    from app.provider_configuration.onboarding import onboarding_status
    from app.provider_configuration.quota_observations import record_observations

    app, actor = profile_app
    service = app.state.provider_configuration_service
    account_a = "a" * 32
    account_b = "b" * 32
    first = service.onboard(
        actor,
        OnboardProvider(integration="cloudflare", api_key=SECRET, cloudflare_account_id=account_a),
    )
    now = datetime.now(UTC)
    observation = ProviderQuotaObservation(
        source="provider",
        unit="neurons",
        scope="account",
        window="day",
        limit=10000,
        remaining=9000,
        observed_at=now,
        valid_until=now + timedelta(minutes=5),
        resets_at=now + timedelta(hours=1),
    )

    with app.state.task_leases._write() as session:
        record_observations(
            app,
            session,
            "cloudflare",
            "cloudflare",
            first.credential_fingerprint,
            None,
            [observation],
            account_id=account_a,
        )
    assert onboarding_status(service, actor, [first])["cloudflare"].quota_observations == [
        observation
    ]
    replaced = service.onboard(
        actor,
        OnboardProvider(
            integration="cloudflare",
            api_key=SECRET,
            cloudflare_account_id=account_b,
            expected_revision=first.revision,
        ),
    )
    assert replaced.credential_fingerprint == first.credential_fingerprint
    assert not onboarding_status(service, actor, [replaced])["cloudflare"].quota_observations

    with app.state.task_leases._write() as session:
        latest = observation.model_copy(update={"remaining": 4000})
        record_observations(
            app,
            session,
            "cloudflare",
            "cloudflare",
            replaced.credential_fingerprint,
            None,
            [latest],
            account_id=account_b,
        )
    assert onboarding_status(service, actor, [replaced])["cloudflare"].quota_observations == [
        latest
    ]


@pytest.mark.parametrize("superseded", ["reset", "fallback_ttl", "success"])
def test_gemini_old_daily_exhaustion_is_unknown(profile_app, superseded):
    from datetime import UTC, datetime, timedelta

    from app.models.provider_configuration import OnboardProvider, ProviderQuotaObservation
    from app.provider_configuration.onboarding import onboarding_status
    from app.provider_configuration.owner_qualification import MODELS
    from app.provider_configuration.quota_observations import record_observations

    app, actor = profile_app
    service = app.state.provider_configuration_service
    profile = service.onboard(actor, OnboardProvider(integration="gemini", api_key=SECRET))
    now = datetime.now(UTC)
    observed = now - timedelta(minutes=2) if superseded == "success" else now - timedelta(days=2)
    expiry = observed + timedelta(hours=1) if superseded != "fallback_ttl" else None
    observation = ProviderQuotaObservation(
        source="provider",
        unit="requests",
        scope="project",
        window="day",
        limit=250,
        remaining=0,
        observed_at=observed,
        resets_at=expiry,
    )
    model = MODELS["gemini"]
    with app.state.task_leases._write() as session:
        record_observations(
            app, session, "gemini", "gemini", profile.credential_fingerprint, model, [observation]
        )
    if superseded == "success":
        assert (
            onboarding_status(service, actor, [profile])["gemini"].quota_observations[0].remaining
            == 0
        )
        with app.state.task_leases._write() as session:
            record_observations(
                app,
                session,
                "gemini",
                "gemini",
                profile.credential_fingerprint,
                model,
                [],
                {"at": now.isoformat(), "requests": 1, "attempted": 1, "units": 1},
            )
    assert not any(
        entry.source == "provider" and entry.scope == "project"
        for entry in onboarding_status(service, actor, [profile])["gemini"].quota_observations
    )

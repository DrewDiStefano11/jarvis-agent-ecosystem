"""Default-off loopback proposals; never live model quality or sandbox proof."""

from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.errors import DomainError
from app.development_agent.config import DevelopmentProviderSettings, build_development_router
from app.development_agent.execution import DevelopmentExecutor
from app.model_providers.contracts import ModelCapability
from app.model_providers.ollama import OllamaProvider
from app.model_providers.registry import ProviderRegistry
from app.model_providers.retry import RetryExecutor, RetryPolicy
from app.model_providers.router import ModelRouter
from app.models.development_dispatch import DevelopmentLimits

pytest_plugins = ["tests.test_development_agent"]

CAPABILITIES = frozenset(
    {
        ModelCapability.CHAT,
        ModelCapability.CODE_GENERATION,
        ModelCapability.STRUCTURED_OUTPUT,
        ModelCapability.TOOL_CALLING,
    }
)


@pytest.mark.asyncio
async def test_queued_development_default_off_never_reads_work_or_builds_provider():
    service = object.__new__(DevelopmentExecutor)
    service.settings = SimpleNamespace(worker_enabled=False)
    assert await service.run_once("worker", SimpleNamespace(actor_id="actor")) is None


@pytest.mark.asyncio
async def test_queued_development_busy_resources_defer_before_work_reads(monkeypatch):
    import app.development_agent.execution as execution

    monkeypatch.setattr(execution, "resources_available", lambda _: False)
    service = object.__new__(DevelopmentExecutor)
    service.settings = SimpleNamespace(worker_enabled=True)
    service.enabled = lambda: None
    service.app = SimpleNamespace(
        state=SimpleNamespace(settings=SimpleNamespace(data_directory="unused"))
    )
    assert await service.run_once("worker", SimpleNamespace(actor_id="actor")) is None


def local_configuration(**changes):
    values = dict(enabled=True, provider="local", model="coding-model", _env_file=None)
    values.update(changes)
    return DevelopmentProviderSettings(**values)


def planning_router(**changes):
    values = dict(
        default_model="planning-model", execution_mode="local_only", capabilities=CAPABILITIES
    )
    values.update(changes)
    provider = OllamaProvider(**values)
    return ModelRouter(ProviderRegistry([provider]), RetryExecutor(RetryPolicy(maximum_attempts=3)))


def test_local_factory_is_separate_and_has_no_physical_retry_or_client_creation(monkeypatch):
    import httpx

    existing = planning_router()
    monkeypatch.setattr(
        httpx, "AsyncClient", lambda *a, **kw: pytest.fail("factory attempted network")
    )
    router = build_development_router(local_configuration(), existing)
    assert router is not None
    assert router is not existing and router.registry is not existing.registry
    assert router.retry.policy.maximum_attempts == 1
    assert existing.retry.policy.maximum_attempts == 3
    selected = router.registry.list()
    assert len(selected) == 1
    assert selected[0].is_local and selected[0].execution_mode == "local_only"
    assert selected[0].default_model == "coding-model"
    assert existing.registry.list()[0].default_model == "planning-model"
    assert ModelCapability.TOOL_CALLING not in selected[0].capabilities


@pytest.mark.parametrize("provider", ["openai", "codex_app_server"])
def test_hosted_development_stays_quarantined(provider):
    assert (
        build_development_router(local_configuration(provider=provider), planning_router()) is None
    )


@pytest.mark.parametrize("change", ["disabled", "remote", "no_code", "no_schema", "inactive_mode"])
def test_unavailable_local_configuration_stays_closed(change):
    settings = local_configuration(enabled=change != "disabled")
    kwargs = {}
    if change == "remote":
        kwargs["base_url"] = "https://models.example.invalid"
    elif change == "no_code":
        kwargs["capabilities"] = CAPABILITIES - {ModelCapability.CODE_GENERATION}
    elif change == "no_schema":
        kwargs["capabilities"] = CAPABILITIES - {ModelCapability.STRUCTURED_OUTPUT}
    elif change == "inactive_mode":
        kwargs["execution_mode"] = "disabled"
    assert build_development_router(settings, planning_router(**kwargs)) is None


def test_local_limits_endpoint_is_bound_without_changing_old_serialized_shape():
    values = dict(
        provider="ollama", model="coding-model", completion_criteria=("Keep the source contract.",)
    )
    original = DevelopmentLimits(**values)
    assert "local_endpoint" not in original.model_dump(mode="json")
    bound = DevelopmentLimits(**values, local_endpoint="http://127.0.0.1:11434")
    assert bound.local_endpoint == "http://127.0.0.1:11434"
    assert bound.model_dump(mode="json")["local_endpoint"] == bound.local_endpoint


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://example.invalid",
        "http://user:private@127.0.0.1:11434",
        "file:///tmp/model",
        "ftp://127.0.0.1:11434",
        "http://127.0.0.1:notaport",
        "http://127.0.0.1:70000",
        "http://127.0.0.1:0",
        "http://127.0.0.1/private",
        "http://127.0.0.1:11434?key=private",
        "http://127.0.0.1:11434#fragment",
    ],
)
def test_invalid_local_admission_endpoints_are_rejected(endpoint):
    with pytest.raises(ValidationError):
        DevelopmentLimits(
            provider="ollama",
            model="coding-model",
            completion_criteria=("Keep source intact.",),
            local_endpoint=endpoint,
        )


def test_executor_checks_current_endpoint_against_independent_admission():
    settings = local_configuration()
    router = build_development_router(settings, planning_router())
    service = object.__new__(DevelopmentExecutor)
    service.settings, service.router = settings, router
    limits = SimpleNamespace(
        provider="ollama", model="coding-model", local_endpoint="http://127.0.0.1:11434"
    )
    root = SimpleNamespace(plan=SimpleNamespace(limits=limits))
    assert service.route(root).allow_remote is False
    limits.local_endpoint = "http://127.0.0.1:11435"
    with pytest.raises(DomainError) as error:
        service.route(root)
    assert error.value.code == "DEVELOPMENT_PROVIDER_CHANGED"


@pytest.mark.asyncio
@pytest.mark.parametrize("expired_authority", ["budget", "creation_approval"])
async def test_expired_queued_admission_does_not_starve_next_native_planning_task(
    development, monkeypatch, expired_authority
):
    import json
    from datetime import datetime, timedelta

    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    import app.development_agent.dispatch as dispatch_module
    from app.db.models import ModelExecutionRow
    from app.development_agent.dispatch import DevelopmentDispatchService
    from app.development_agent.repository import DevelopmentDispatchRow
    from app.models.identity import AssignPermissionRequest
    from tests.test_autonomous_worker import (
        VALID_RESULT,
        FakeRouter,
        configure_worker,
        create_assembly_and_runtime,
    )

    app, actor, operator, authority, _, target, _, context = development
    monkeypatch.setattr("app.development_agent.execution.resources_available", lambda _: True)
    settings = local_configuration().model_copy(update={"worker_enabled": True})
    service = DevelopmentExecutor(
        app, settings, build_development_router(settings, planning_router())
    )
    policy = DevelopmentLimits(
        provider="ollama",
        model="coding-model",
        local_endpoint="http://127.0.0.1:11434",
        completion_criteria=("The accessor returns the configured value.",),
        queued_for_worker=True,
    )
    dispatches = DevelopmentDispatchService(app)
    preview = dispatches.preview(actor, context.workspace_id, authority, context.selection, policy)
    dispatches.admit(
        operator,
        actor,
        context.workspace_id,
        authority,
        context.selection,
        policy,
        preview.plan_hash,
    )
    app.state.repository.reload()
    second = app.state.repository.tasks["task-completed"]
    second.status, second.startedAt, second.completedAt, second.result = "queued", None, None, None
    app.state.repository.persist()
    for permission in app.state.identity_service.list_definitions("permission", 0, 100):
        if permission.resource_type != "task":
            continue
        app.state.identity_service.assign_permission(
            actor.actor_id,
            AssignPermissionRequest(
                permission_id=permission.id,
                effect="allow",
                resource_type="task",
                resource_id=second.id,
            ),
        )
    configure_worker(app, actor.actor_id, FakeRouter([json.dumps(VALID_RESULT)]))
    client = TestClient(app)
    create_assembly_and_runtime(
        client, app, actor.actor_id, run_id="after-expired-development", task_id=second.id
    )
    app.state.autonomous_worker_service.development_executor = service

    class ExpiredClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + timedelta(hours=1)

    if expired_authority == "budget":
        monkeypatch.setattr(dispatch_module, "datetime", ExpiredClock)
    else:
        from app.db.models import AuditEventRow

        # Expire only the creation approval; keep the native lease and
        # independently timed development budget live.
        with app.state.repository.session_factory.begin() as session:
            event = session.get(AuditEventRow, authority.approval_id)
            event.payload = {
                **event.payload,
                "payload": {
                    **event.payload["payload"],
                    "expiresAt": "2000-01-01T00:00:00+00:00",
                },
            }
    result = await app.state.autonomous_worker_service.run_once(authority.worker_id)
    assert result.taskId == second.id
    assert (target / "source.py").read_bytes() == b"value = 1\n"
    with app.state.repository.session_factory() as session:
        assert session.scalar(select(func.count()).select_from(DevelopmentDispatchRow)) == 0
        assert (
            session.scalar(
                select(func.count())
                .select_from(ModelExecutionRow)
                .where(ModelExecutionRow.task_id == second.id)
            )
            == 1
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("health_stop", [False, True])
@pytest.mark.parametrize("workspace", [None, "improvement"], indirect=True)
@pytest.mark.parametrize("dispatch_mode", ["manual", "worker"])
async def test_real_fixture_http_proposal_requires_native_source_approval_and_replays(
    development, health_stop, dispatch_mode, monkeypatch
):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from app.development_agent.dispatch import DevelopmentDispatchService
    from app.models.source_mutation import ApplySourceMutation, ApproveSourceMutation
    from tests.test_development_agent import proposal
    from tests.test_development_execution import grant_editing

    app, actor, operator, authority, _, target, _, context = development
    monkeypatch.setattr("app.development_agent.execution.resources_available", lambda _: True)
    calls = []

    class FixtureOllama(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def reply(self, payload):
            body = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if health_stop:
                with app.state.repository.session_factory() as session, session.begin():
                    if dispatch_mode == "worker":
                        service.settings.worker_enabled = False
                    elif admitted.plan.improvement_evidence:
                        from app.self_improvement.repository import ImprovementRecordRow

                        row = session.get(
                            ImprovementRecordRow,
                            admitted.plan.improvement_evidence.entry.baseline_id,
                        )
                        payload = json.loads(json.dumps(row.payload))
                        payload["proposals"][0]["experiment"]["candidate_description"] = (
                            "Changed after independent admission"
                        )
                        row.payload = payload
                    else:
                        from app.db.models import SystemStateRow

                        session.get(SystemStateRow, 1).emergency_stop = True
            self.reply({"models": [{"name": "coding-model"}]})

        def do_POST(self):
            calls.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.reply(
                {
                    "model": "coding-model",
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 100,
                    "eval_count": 200,
                    "message": {
                        "role": "assistant",
                        "content": proposal(context).model_dump_json(),
                    },
                }
            )

    server = ThreadingHTTPServer(("127.0.0.1", 0), FixtureOllama)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        endpoint = f"http://127.0.0.1:{server.server_port}"
        settings = local_configuration().model_copy(
            update={"worker_enabled": dispatch_mode == "worker"}
        )
        route = planning_router(base_url=endpoint)
        route.capacity = app.state.model_router.capacity
        route.capacity.resources = lambda: True
        service = DevelopmentExecutor(app, settings, build_development_router(settings, route))
        assert service.router.capacity is route.capacity
        if dispatch_mode == "worker":
            native_worker = app.state.autonomous_worker_service
            native_worker.development_executor = service
            native_worker.router = planning_router(base_url=endpoint)
            app.state.settings.autonomous_worker_enabled = True
            app.state.settings.model_execution_mode = "local_only"
            app.state.settings.autonomous_worker_actor_id = actor.actor_id
        policy = DevelopmentLimits(
            provider="ollama",
            model="coding-model",
            local_endpoint=endpoint,
            completion_criteria=("The accessor returns the configured value.",),
            queued_for_worker=dispatch_mode == "worker",
        )
        dispatches = DevelopmentDispatchService(app)
        preview = dispatches.preview(
            actor, context.workspace_id, authority, context.selection, policy
        )
        admitted = dispatches.admit(
            operator,
            actor,
            context.workspace_id,
            authority,
            context.selection,
            policy,
            preview.plan_hash,
        )
        assert admitted.plan.limits.local_endpoint == endpoint
        if admitted.plan.task_id.startswith("task-improve-"):
            assert admitted.plan.improvement_evidence is not None
            assert admitted.plan.improvement_evidence.entry.task_id == admitted.plan.task_id
        else:
            assert "improvement_evidence" not in admitted.plan.model_dump(mode="json")
        command = (
            "queued-" + admitted.plan.plan_hash
            if dispatch_mode == "worker"
            else "local-fixture-proposal"
        )
        args = (actor, context.workspace_id, authority, context.selection, command)
        if dispatch_mode == "manual":
            service.settings.worker_enabled = True
            assert await service.run_once(authority.worker_id, actor) is None
            service.settings.worker_enabled = False
        if health_stop:
            with pytest.raises(DomainError):
                if dispatch_mode == "worker":
                    await native_worker.run_once(authority.worker_id)
                else:
                    await service.execute(*args)
            assert not calls
            assert (target / "source.py").read_bytes() == b"value = 1\n"
            assert not (target / "new.py").exists()
            return
        result = (
            await native_worker.run_once(authority.worker_id)
            if dispatch_mode == "worker"
            else await service.execute(*args)
        )
        assert route.capacity.snapshot().occupiedSlots == 0
        assert result.state == "awaiting_source_approval" and len(calls) == 1
        assert calls[0]["model"] == "coding-model" and "tools" not in calls[0]
        assert authority.lease_token not in json.dumps(calls)
        assert context.context_hash in json.dumps(calls)
        if admitted.plan.improvement_evidence:
            evidence = admitted.plan.improvement_evidence
            assert evidence.proposal.experiment is not None
            assert evidence.proposal.experiment.model_dump(mode="json")["primary"][0][
                "observation_id"
            ] in json.dumps(calls)
            assert evidence.analysis_digest in json.dumps(calls)
            assert "recorded-improvement-evidence" in json.dumps(calls)
        assert (target / "source.py").read_bytes() == b"value = 1\n" and not (
            target / "new.py"
        ).exists()
        assert await service.execute(*args) == result
        if dispatch_mode == "worker":
            from datetime import UTC, datetime, timedelta

            from app.db.models import TaskLeaseRow

            expiring = datetime.now(UTC) + timedelta(seconds=15)
            with app.state.repository.session_factory.begin() as session:
                session.get(TaskLeaseRow, admitted.plan.task_id).expires_at = expiring
            original_renew = app.state.task_leases.renew_lease

            def revoke_before_write(*args, **kwargs):
                settings.worker_enabled = False
                return original_renew(*args, **kwargs)

            with monkeypatch.context() as patch:
                patch.setattr(app.state.task_leases, "renew_lease", revoke_before_write)
                with pytest.raises(DomainError) as denied:
                    await service.run_once(authority.worker_id, actor)
                assert denied.value.code == "DEVELOPMENT_WORKER_DISABLED"
            with app.state.repository.session_factory() as session:
                lease = session.get(TaskLeaseRow, admitted.plan.task_id)
                assert lease.expires_at.replace(tzinfo=UTC) == expiring
            settings.worker_enabled = True
            assert await service.run_once(authority.worker_id, actor) is None
            with app.state.repository.session_factory() as session:
                lease = session.get(TaskLeaseRow, admitted.plan.task_id)
                assert lease.lease_token == authority.lease_token
                assert lease.expires_at.replace(tzinfo=UTC) > expiring
            restarted = DevelopmentExecutor(app, settings, service.router)
            assert await restarted.run_once(authority.worker_id, actor) is None
        assert len(calls) == 1
        _, editing = dispatches.editing(actor, context.workspace_id, authority, result.dispatch_id)
        grant_editing(app, actor, operator, admitted.plan.task_id)
        mutation_plan = service.mutations.preview(actor, editing.record_id)
        approval = service.mutations.approve(
            operator,
            ApproveSourceMutation(
                editing_record_id=editing.record_id, expected_plan_hash=mutation_plan.plan_hash
            ),
        )
        request = ApplySourceMutation(
            editing_record_id=editing.record_id,
            expected_plan_hash=mutation_plan.plan_hash,
            approval_id=approval.approval_id,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        with pytest.raises(DomainError):
            service.apply_approved(
                actor,
                context.workspace_id,
                authority,
                result.dispatch_id,
                request.model_copy(update={"approval_id": "foreign"}),
            )
        assert (target / "source.py").read_bytes() == b"value = 1\n"
        mutation = service.apply_approved(
            actor, context.workspace_id, authority, result.dispatch_id, request
        )
        assert mutation.state == "complete"
        assert (target / "source.py").read_bytes() == b"value = 2\n"
        assert (target / "new.py").read_bytes().startswith(b"from source import value")
        assert (await service.execute(*args)).state == "mutation_recorded" and len(calls) == 1
        handoff = service.handoff(
            actor, context.workspace_id, authority, result.dispatch_id, request
        )
        assert not handoff.validation_passed and not handoff.publication_ready
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("change", ["disabled", "hosted", "mode", "tools", "retry", "endpoint"])
def test_executor_live_configuration_changes_never_reuse_local_authority(change):
    settings = local_configuration()
    router = build_development_router(settings, planning_router())
    service = object.__new__(DevelopmentExecutor)
    service.settings, service.router = settings, router
    limits = DevelopmentLimits(
        provider="ollama",
        model="coding-model",
        local_endpoint="http://127.0.0.1:11434",
        completion_criteria=("Preserve authority.",),
    )
    if change == "disabled":
        settings.enabled = False
    elif change == "hosted":
        settings.provider = "openai"
    elif change == "mode":
        router.registry.list()[0].execution_mode = "free_only"
    elif change == "tools":
        router.registry.list()[0].capabilities |= {ModelCapability.TOOL_CALLING}
    elif change == "retry":
        router.retry = RetryExecutor(RetryPolicy(maximum_attempts=2))
    elif change == "endpoint":
        router.registry.list()[0].base_url = "http://127.0.0.1:11435"
    with pytest.raises(DomainError) as error:
        service.route(SimpleNamespace(plan=SimpleNamespace(limits=limits)))
    assert error.value.code in {"DEVELOPMENT_EXECUTION_DISABLED", "DEVELOPMENT_PROVIDER_CHANGED"}


def test_invalid_local_endpoint_errors_never_echo_untrusted_port():
    private = "private-port-fixture-value"
    with pytest.raises(ValidationError) as error:
        DevelopmentLimits(
            provider="ollama",
            model="coding-model",
            local_endpoint=f"http://127.0.0.1:{private}",
            completion_criteria=("Keep source unchanged.",),
        )
    assert private not in str(error.value)


@pytest.mark.parametrize("model", ["coding-cloud", "coding:cloud", "coding:CLOUD"])
def test_cloud_model_identifiers_never_enable_development(model):
    settings = local_configuration(model=model)
    assert build_development_router(settings, planning_router()) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["disabled", "endpoint", "model", "worker_authority"])
async def test_revocation_during_provider_health_prevents_inference_post(
    change, creation, monkeypatch
):
    import httpx

    from tests.test_development_provider import request

    settings = local_configuration(timeout_seconds=3)
    app, actor, _, _, workspace_id, authority, _ = creation
    calls = []
    selected = None
    authority_revoked = False

    def resources_available(_):
        nonlocal authority_revoked
        authority_revoked = True
        return True

    def transport(wire):
        calls.append((wire.method, str(wire.url)))
        if len(calls) == 1:
            if change == "disabled":
                settings.enabled = False
            elif change == "endpoint":
                selected.base_url = "http://127.0.0.1:11435"
            elif change == "model":
                settings.model = "another-model"
        if wire.method == "GET":
            return httpx.Response(200, json={"models": [{"name": "coding-model"}]})
        return httpx.Response(
            200,
            json={
                "model": "coding-model",
                "message": {"role": "assistant", "content": "{}"},
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 1,
                "eval_count": 1,
            },
        )

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434", transport=httpx.MockTransport(transport), trust_env=False
    ) as client:
        router = build_development_router(settings, planning_router(client=client))
        selected = router.registry.list()[0]
        root = SimpleNamespace(
            plan=SimpleNamespace(
                limits=SimpleNamespace(
                    provider="ollama",
                    model="coding-model",
                    local_endpoint="http://127.0.0.1:11434",
                    coding_profile_sha256=None,
                ),
                improvement_evidence=None,
            )
        )
        record = SimpleNamespace(
            reservation=SimpleNamespace(request=request(), dispatch_id="fixture-dispatch")
        )
        service = DevelopmentExecutor(app, settings, router)
        monkeypatch.setattr(service.dispatches, "remaining_seconds", lambda _: 5)
        monkeypatch.setattr(
            "app.development_agent.execution.resources_available", resources_available
        )

        def check(*args, **kwargs):
            if authority_revoked:
                raise DomainError("DEVELOPMENT_AUTHORITY_LOST", "Revoked", status_code=403)
            service.route(root)
            return root, None

        monkeypatch.setattr(service, "check", check)
        token = service._worker_dispatch.set(change == "worker_authority")
        try:
            with pytest.raises(DomainError) as error:
                await service.call(actor, workspace_id, authority, record, root)
        finally:
            service._worker_dispatch.reset(token)
        if change == "worker_authority":
            assert error.value.code == "DEVELOPMENT_AUTHORITY_LOST"
        else:
            assert error.value.code in {
                "DEVELOPMENT_EXECUTION_DISABLED",
                "DEVELOPMENT_PROVIDER_CHANGED",
            }
        assert calls and all(method == "GET" for method, _ in calls)


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["local_only", "free_only"])
@pytest.mark.parametrize("model", ["coding-cloud", "coding:cloud", "coding:CLOUD"])
async def test_native_ollama_cloud_names_are_refused_before_any_http_client(
    monkeypatch, mode, model
):
    import httpx

    from app.model_providers.errors import ProviderExecutionDisabledError
    from tests.test_development_provider import request

    def forbidden(*args, **kwargs):
        pytest.fail("Cloud identifier must be denied before HTTP construction")

    monkeypatch.setattr(httpx, "AsyncClient", forbidden)
    engine = OllamaProvider(default_model=model, execution_mode=mode, capabilities=CAPABILITIES)
    with pytest.raises(ProviderExecutionDisabledError):
        await engine.execute(request(model=model))


@pytest.mark.asyncio
async def test_queued_development_emergency_stop_is_normalized_without_stopping_polling():
    from app.autonomous_worker.__main__ import _run_once_resilient
    from app.autonomous_worker.errors import AutonomousWorkerError
    from app.autonomous_worker.service import AutonomousWorkerService

    class StoppedDevelopment:
        async def run_once(self, worker_id, actor):
            raise DomainError("EMERGENCY_STOP_ACTIVE", "Stopped", status_code=423)

    service = object.__new__(AutonomousWorkerService)
    service.validate_enabled = lambda: None
    service.settings = SimpleNamespace(autonomous_worker_actor_id="actor")
    service.runtime = SimpleNamespace(authenticate_actor=lambda _: object())
    service.executions = SimpleNamespace(iter_cancelled_before_dispatch_pages=lambda _: ())
    service.development_executor = StoppedDevelopment()
    with pytest.raises(AutonomousWorkerError) as error:
        await service.run_once("worker")
    assert error.value.code == "EXECUTION_EMERGENCY_STOPPED"
    for _ in range(2):
        assert await _run_once_resilient(service, "worker") is None


@pytest.mark.asyncio
async def test_coding_qualification_refusal_does_not_stop_worker_polling():
    from app.autonomous_worker.__main__ import _run_once_resilient

    class CodingWorker:
        calls = 0

        async def run_once(self, worker_id):
            self.calls += 1
            if self.calls == 1:
                raise DomainError("DEVELOPMENT_CODING_QUALIFICATION_REQUIRED", "Changed model", 409)
            return worker_id

    service = CodingWorker()
    assert await _run_once_resilient(service, "worker") is None
    assert await _run_once_resilient(service, "worker") == "worker"

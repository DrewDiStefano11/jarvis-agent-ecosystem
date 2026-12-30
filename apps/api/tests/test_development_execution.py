"""Real native pipeline with mocked provider transport; not real-model quality proof."""

import asyncio
import json
import re
from hashlib import sha256

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow
from app.development_agent.config import DevelopmentProviderSettings
from app.development_agent.execution import DevelopmentExecutor
from app.development_agent.provider import OpenAIProposalProvider
from app.development_agent.repository import DevelopmentDispatchRow
from app.model_providers.registry import ProviderRegistry
from app.model_providers.retry import RetryExecutor, RetryPolicy
from app.model_providers.router import ModelRouter
from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
from app.models.source_mutation import ApplySourceMutation, ApproveSourceMutation
from app.source_edit_planning.repository import SourceEditingPlanRow
from tests.test_development_dispatch import admit

pytest_plugins = ["tests.test_development_agent", "tests.test_development_provider"]
# The provider policy is bypassed only inside fixtures that forbid constructing
# a real HTTP transport. Unmocked production-denial tests remain in provider.py.
pytestmark = pytest.mark.usefixtures("mock_transport_execution")

KEY = "unit-private-execution-key"


def output(request):
    body = json.loads(request.content)
    text = body["input"][-1]["content"]
    context_hash = re.search(r"exact context_hash is ([a-f0-9]{64})", text)[1]
    proposal = dict(
        schema_version="1.0",
        context_hash=context_hash,
        summary="Expose the current value from a reusable module.",
        completion_criteria=["The accessor returns the current configured value."],
        files=[
            dict(
                operation="modify",
                path="source.py",
                before_digest=sha256(b"value = 1\n").hexdigest(),
                text="value = 2\n",
            ),
            dict(
                operation="add",
                path="new.py",
                before_digest=None,
                text="from source import value\n\ndef current_value():\n    return value\n",
            ),
        ],
    )
    return dict(
        id="resp_execution-test",
        model="coding-model",
        status="completed",
        output=[
            dict(
                type="message",
                role="assistant",
                status="completed",
                content=[dict(type="output_text", text=json.dumps(proposal))],
            )
        ],
        usage=dict(input_tokens=100, output_tokens=200, total_tokens=300),
    )


def executor(app, client, *, enabled=True):
    settings = DevelopmentProviderSettings(
        enabled=enabled,
        provider="openai",
        model="coding-model",
        openai_api_key=SecretStr(KEY),
        timeout_seconds=3,
    )
    assert isinstance(client._transport, httpx.MockTransport)
    engine = OpenAIProposalProvider(
        api_key=SecretStr(KEY),
        default_model="coding-model",
        enabled=True,
        timeout_seconds=3,
    )
    engine._client = client
    router = ModelRouter(ProviderRegistry([engine]), RetryExecutor(RetryPolicy(maximum_attempts=1)))

    class FixtureExecutor(DevelopmentExecutor):
        def enabled(self):
            if not self.settings.enabled:
                raise DomainError("DEVELOPMENT_EXECUTION_DISABLED", "Disabled", 409)

        def route(self, root):
            requirements = super().route(root)
            requirements.allow_remote = True  # MockTransport only; no network transport.
            return requirements

    service = FixtureExecutor(app, settings, router)
    service.monitor_interval_seconds = 0.01
    return service


def grant_editing(app, actor, operator, task_id="task-demo"):
    permission = app.state.identity_service.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key="self_build.workspace.source_edit",
            display_name="Edit reviewed development source",
            resource_type="task",
            action="source_edit",
        ),
    )
    for principal in (actor, operator):
        app.state.identity_service.assign_permission(
            principal.actor_id,
            AssignPermissionRequest(
                permission_id=permission.id,
                effect="allow",
                resource_type="task",
                resource_id=task_id,
            ),
        )


def test_selected_context_fits_budget_with_large_unselected_inventory():
    from types import SimpleNamespace

    from app.development_agent.request import build_request
    from app.models.development_agent import RepositoryContext
    from app.models.development_dispatch import AssemblyLimits, DevelopmentLimits
    from app.self_build.policy import digest
    from tests.test_context_assembler import assembler, task
    from tests.test_development_navigation import context

    payload = context().model_dump(mode="json", exclude={"context_hash"})
    payload["observation"]["entries"].extend(
        {"path": f"unselected_fixture_{index:04d}.py", "kind": "file"} for index in range(500)
    )
    payload["code_state"]["changes"] = [
        {
            "path": "source.py",
            "before_hash": "a" * 64,
            "after_hash": sha256(b"from source import value\nvalue = 1\n").hexdigest(),
            "before_mode": "100644",
            "after_mode": "100644",
        },
        {
            "path": "test_source.py",
            "before_hash": "d" * 64,
            "after_hash": "e" * 64,
            "before_mode": "100644",
            "after_mode": "100644",
        },
    ]
    # Use the same canonical observation shape and digest as the native reader.
    measured = RepositoryContext(**payload, context_hash="0" * 64)
    measured = measured.model_copy(
        update={"context_hash": digest(measured.model_dump(mode="json", exclude={"context_hash"}))}
    )
    context_assembler = assembler(maximum_tokens=8192)
    admission = SimpleNamespace(
        plan=SimpleNamespace(
            assembly_limits=AssemblyLimits.capture(context_assembler),
            limits=DevelopmentLimits(
                provider="ollama",
                model="fixture-model",
                completion_criteria=("Preserve the value accessor.",),
                output_tokens_per_dispatch=1024,
            ),
            improvement_evidence=None,
        )
    )

    request, manifest = build_request(context_assembler, task(), measured, admission, "fixture", 3)

    prompt = "\n".join(message.content for message in request.messages)
    assert manifest["budget"]["withinBudget"]
    assert measured.context_hash in prompt
    assert json.dumps("from source import value\nvalue = 1\n") in prompt
    assert "unselected_fixture_" not in prompt
    assert "test_source.py" not in prompt
    assert len(measured.observation.entries) == 502
    assert f'"before_hash": {json.dumps("a" * 64)}' in prompt
    assert len(measured.code_state.changes) == 2


@pytest.mark.asyncio
async def test_wire_dispatch_plan_real_mutation_restart_and_replay_do_not_recall_model(development):
    app, actor, operator, authority, _, target, _, context = development
    admit(development)
    calls = []
    unselected = {entry.path for entry in context.observation.entries} - set(
        context.selection.paths
    )
    assert unselected

    async def transport(request):
        body = json.loads(request.content)
        prompt = "\n".join(message["content"] for message in body["input"])
        for path in context.selection.paths:
            assert f'"path": {json.dumps(path)}' in prompt
        for path in unselected:
            assert f'"path": {json.dumps(path)}' not in prompt
        assert sha256(b"value = 1\n").hexdigest() in prompt
        assert context.context_hash in prompt
        calls.append(request)
        return httpx.Response(200, json=output(request))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(transport), trust_env=False
    ) as client:
        service = executor(app, client)
        args = (actor, context.workspace_id, authority, context.selection, "feature")
        result = await service.execute(*args)
        assert result.state == "awaiting_source_approval" and not result.current_source_measured
        assert await service.execute(*args) == result
        assert len(calls) == 1 and not (target / "new.py").exists()
        stored, editing = service.dispatches.editing(
            actor, context.workspace_id, authority, result.dispatch_id
        )
        assert stored.reservation.context == context
        assert stored.response.total_tokens == 300
        assert editing.record_id == result.editing_record_id
        grant_editing(app, actor, operator)
        plan = service.mutations.preview(actor, editing.record_id)
        approval = service.mutations.approve(
            operator,
            ApproveSourceMutation(
                editing_record_id=editing.record_id,
                expected_plan_hash=plan.plan_hash,
            ),
        )
        request = ApplySourceMutation(
            editing_record_id=editing.record_id,
            expected_plan_hash=plan.plan_hash,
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
        assert (
            mutation.state == "complete" and (target / "source.py").read_bytes() == b"value = 2\n"
        )
        handoff = service.handoff(
            actor, context.workspace_id, authority, result.dispatch_id, request
        )
        assert handoff.source_history.record == mutation
        assert (
            handoff.native_source.source_inspection.code_state == editing.plan.expected_code_state
        )
        assert handoff.requested_validation == editing.plan.validation_plan
        assert not handoff.validation_passed and not handoff.publication_ready
        assert authority.lease_token not in handoff.model_dump_json()
        replay = await service.execute(*args)
        assert replay.state == "mutation_recorded" and len(calls) == 1

        from types import SimpleNamespace

        from app.main import create_app
        from app.remote_control.access import RemoteControlAccess

        restarted = create_app(database_url=app.state.settings.database_url)
        try:
            for key in (
                "self_build_enabled",
                "self_build_repositories_json",
                "self_build_git_executable",
                "self_build_git_sha256",
            ):
                setattr(restarted.state.settings, key, getattr(app.state.settings, key))
            restarted.state.remote_control_service = SimpleNamespace(
                access=RemoteControlAccess(
                    restarted.state.identity_service,
                    operator.actor_id,
                    SecretStr("x" * 48),
                )
            )
            recovered = executor(restarted, client)
            assert (await recovered.execute(*args)).state == "mutation_recorded"
            assert len(calls) == 1 and (target / "new.py").read_bytes().startswith(
                b"from source import value"
            )
        finally:
            restarted.state.engine.dispose()
    with app.state.repository.session_factory() as session:
        audit = session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type.like("development.%"))
        ).all()
        assert KEY not in json.dumps([event.payload for event in audit])


@pytest.mark.asyncio
async def test_binding_checkpoint_crash_recovers_the_exact_plan_without_provider_recall(
    development, monkeypatch
):
    app, actor, _, authority, _, _, _, context = development
    admit(development)
    calls = []

    def transport(request):
        calls.append(request)
        return httpx.Response(200, json=output(request))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(transport), trust_env=False
    ) as client:
        service = executor(app, client)
        acknowledge = service.dispatches.acknowledge

        def crash(*args, **kwargs):
            if args[3].editing_binding is not None:
                raise RuntimeError("simulated binding checkpoint gap")
            return acknowledge(*args, **kwargs)

        monkeypatch.setattr(service.dispatches, "acknowledge", crash)
        args = (actor, context.workspace_id, authority, context.selection, "checkpoint-gap")
        with pytest.raises(RuntimeError):
            await service.execute(*args)
        monkeypatch.setattr(service.dispatches, "acknowledge", acknowledge)
        result = await service.execute(*args)
        assert result.editing_record_id and len(calls) == 1
        with service.dispatches.repository.sessions() as session:
            assert len(session.scalars(select(SourceEditingPlanRow)).all()) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "code,category",
    [
        ("DEVELOPMENT_BUDGET_EXHAUSTED", "budget_exceeded"),
        ("DEVELOPMENT_PROVIDER_CHANGED", "provider_configuration_failure"),
    ],
)
async def test_domain_failure_retains_actual_durable_category(
    development, monkeypatch, code, category
):
    app, actor, _, authority, _, _, _, context = development
    admit(development)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: pytest.fail("no inference"))
    ) as client:
        service = executor(app, client)

        async def fail(*args, **kwargs):
            raise DomainError(code, "Sanitized expected failure", 409)

        monkeypatch.setattr(service, "call", fail)
        with pytest.raises(DomainError) as error:
            await service.execute(
                actor, context.workspace_id, authority, context.selection, "domain-failure"
            )
        assert error.value.code == code
        with service.dispatches.repository.sessions() as session:
            row = session.scalar(select(DevelopmentDispatchRow))
            assert row.payload["failure"]["category"] == category
            assert (
                len(
                    list(
                        session.scalars(
                            select(AuditEventRow).where(
                                AuditEventRow.event_type == "development.dispatch.failed"
                            )
                        )
                    )
                )
                == 1
            )
            assert not list(session.scalars(select(SourceEditingPlanRow)))


@pytest.mark.asyncio
async def test_provider_failure_is_sanitized_durable_and_keeps_the_consumed_slot(development):
    app, actor, _, authority, _, target, _, context = development
    admit(development)
    calls = []

    def transport(request):
        calls.append(request)
        return httpx.Response(
            429, json={"error": {"type": "insufficient_quota", "message": KEY + " private-body"}}
        )

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(transport), trust_env=False
    ) as client:
        service = executor(app, client)
        args = (actor, context.workspace_id, authority, context.selection, "quota")
        with pytest.raises(DomainError) as failure:
            await service.execute(*args)
        assert failure.value.code == "DEVELOPMENT_PROVIDER_FAILED"
        assert failure.value.__cause__ is None and failure.value.__context__ is None
        for command in ("quota", "next"):
            with pytest.raises(DomainError) as error:
                await service.execute(*args[:-1], command)
            assert error.value.code == "DEVELOPMENT_DISPATCH_OUTCOME_UNKNOWN"
        assert len(calls) == 1 and (target / "source.py").read_bytes() == b"value = 1\n"
        with service.dispatches.repository.sessions() as session:
            row = session.scalar(select(DevelopmentDispatchRow))
            assert row.payload["failure"]["category"] == "hard_quota_exhausted"
            assert KEY not in json.dumps(row.payload) and "private-body" not in json.dumps(
                row.payload
            )
            assert not session.scalars(select(SourceEditingPlanRow)).all()


@pytest.mark.asyncio
@pytest.mark.parametrize("boundary", ["stop", "caller_cancel"])
async def test_inflight_cancellation_closes_transport_and_prevents_late_source_plan(
    development, boundary
):
    app, actor, _, authority, _, target, _, context = development
    admit(development)
    started, cancelled = asyncio.Event(), asyncio.Event()

    async def transport(request):
        started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(transport), trust_env=False
    ) as client:
        service = executor(app, client)
        task = asyncio.create_task(
            service.execute(actor, context.workspace_id, authority, context.selection, "cancel")
        )
        await started.wait()
        if boundary == "stop":
            with service.dispatches.repository.leases._write() as session:
                session.get(SystemStateRow, 1).emergency_stop = True
            with pytest.raises(DomainError):
                await task
        else:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        assert cancelled.is_set()
        with service.dispatches.repository.sessions() as session:
            assert not session.scalars(select(SourceEditingPlanRow)).all()
            stored = session.scalar(select(DevelopmentDispatchRow))
            assert stored.payload["response"] is None
        assert (target / "source.py").read_bytes() == b"value = 1\n"


@pytest.mark.asyncio
async def test_disabled_execution_precedes_reservation_and_transport(development):
    app, actor, _, authority, _, _, _, context = development
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: pytest.fail("network"))
    ) as client:
        service = executor(app, client, enabled=False)
        with pytest.raises(DomainError) as error:
            await service.execute(
                actor, context.workspace_id, authority, context.selection, "disabled"
            )
        assert error.value.code == "DEVELOPMENT_EXECUTION_DISABLED"
        with service.dispatches.repository.sessions() as session:
            assert not session.scalars(select(DevelopmentDispatchRow)).all()


@pytest.mark.asyncio
async def test_source_conflict_preserves_known_response_and_repairs_within_same_budget(development):
    app, actor, _, authority, _, target, _, context = development
    admit(development)
    calls = []

    def transport(request):
        calls.append(request)
        reply = output(request)
        if len(calls) == 1:
            (target / "source.py").write_bytes(b"value = 3\n")
        else:
            proposal = json.loads(reply["output"][0]["content"][0]["text"])
            proposal["files"][0].update(
                before_digest=sha256(b"value = 3\n").hexdigest(), text="value = 4\n"
            )
            reply["output"][0]["content"][0]["text"] = json.dumps(proposal)
        return httpx.Response(200, json=reply)

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(transport), trust_env=False
    ) as client:
        service = executor(app, client)
        args = (actor, context.workspace_id, authority, context.selection)
        with pytest.raises(DomainError) as error:
            await service.execute(*args, "stale")
        assert error.value.code == "DEVELOPMENT_CONTEXT_STALE"
        with service.dispatches.repository.sessions() as session:
            record = session.scalar(select(DevelopmentDispatchRow))
            assert record.payload["response"]["total_tokens"] == 300
            assert (
                record.payload["failure"] is None
                and not session.scalars(select(SourceEditingPlanRow)).all()
            )
        repaired = await service.execute(*args, "repair")
        assert repaired.ordinal == 2 and len(calls) == 2
        with pytest.raises(DomainError) as error:
            await service.execute(*args, "exhausted")
        assert error.value.code == "DEVELOPMENT_BUDGET_EXHAUSTED"
        assert len(calls) == 2 and (target / "source.py").read_bytes() == b"value = 3\n"


@pytest.mark.asyncio
async def test_production_executor_refuses_even_an_enabled_injected_router():
    from types import SimpleNamespace

    class Probe(DevelopmentExecutor):
        def __init__(self):
            self.settings = SimpleNamespace(enabled=True)
            self.router = object()
            self.dispatches = None  # Admission/reservation must never be reached.

    with pytest.raises(DomainError) as failure:
        await Probe().execute(None, "workspace", None, None, "command")
    assert failure.value.code == "DEVELOPMENT_EXECUTION_DISABLED"


@pytest.mark.asyncio
async def test_binding_deadline_at_commit_rolls_back_without_discarding_known_response(
    development, monkeypatch
):
    from datetime import UTC, timedelta

    from app.development_agent import dispatch as dispatch_module

    app, actor, _, authority, _, _, _, context = development
    _, root = admit(development)
    future = root.admitted_at + timedelta(seconds=root.plan.limits.maximum_seconds + 1)

    class ExpiredClock:
        @staticmethod
        def now(tz=UTC):
            return future

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json=output(request))),
        trust_env=False,
    ) as client:
        service = executor(app, client)
        event = service.dispatches.creation.git.event

        def expire(session, row, principal, kind, payload):
            result = event(session, row, principal, kind, payload)
            if kind == "development.dispatch.planned":
                monkeypatch.setattr(dispatch_module, "datetime", ExpiredClock)
            return result

        monkeypatch.setattr(service.dispatches.creation.git, "event", expire)
        with pytest.raises(DomainError) as failure:
            await service.execute(actor, context.workspace_id, authority, context.selection, "late")
        assert failure.value.code == "DEVELOPMENT_BUDGET_EXHAUSTED"
        with app.state.repository.session_factory() as session:
            row = session.scalar(select(DevelopmentDispatchRow))
            assert row.payload["response"] is not None and row.payload["editing_binding"] is None
            assert len(session.scalars(select(SourceEditingPlanRow)).all()) == 1
            assert not session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.event_type == "development.dispatch.planned"
                )
            ).all()


@pytest.mark.asyncio
async def test_development_commit_preparation_binds_real_mutation_and_recovers_lost_ack(
    development, monkeypatch
):
    from copy import deepcopy
    from datetime import UTC, datetime, timedelta
    from pathlib import Path
    from types import SimpleNamespace

    from fastapi.testclient import TestClient

    from app.db.models import OutboxEventRow
    from app.main import create_app
    from app.models.git_commit import CommitMetadata, CommitPerson
    from app.models.git_commit_authorization import (
        ApproveCommitInspection,
        ApproveNativeCommitPreparation,
        CommitSelection,
        PrepareNativeCommitRequest,
        PreviewCommitPreparation,
    )
    from app.remote_control.access import RemoteControlAccess
    from app.self_build import commit_service as prep_module

    app, actor, operator, authority, _, target, _, context = development
    assert callable(getattr(DevelopmentExecutor, "prepare_commit", None)), (
        "Missing development commit preparation"
    )
    admit(development)
    calls = []

    def transport(request):
        calls.append(request)
        return httpx.Response(200, json=output(request))

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(transport), trust_env=False
    ) as provider:
        service = executor(app, provider)
        iteration = await service.execute(
            actor, context.workspace_id, authority, context.selection, "develop-to-prepare"
        )
        grant_editing(app, actor, operator)
        plan = service.mutations.preview(actor, iteration.editing_record_id)
        approval = service.mutations.approve(
            operator,
            ApproveSourceMutation(
                editing_record_id=iteration.editing_record_id, expected_plan_hash=plan.plan_hash
            ),
        )
        mutation = ApplySourceMutation(
            editing_record_id=iteration.editing_record_id,
            expected_plan_hash=plan.plan_hash,
            approval_id=approval.approval_id,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        service.apply_approved(
            actor, context.workspace_id, authority, iteration.dispatch_id, mutation
        )
        prep = app.state.self_build_commit_service
        permission = app.state.identity_service.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key="self_build.git.commit.prepare",
                display_name="Prepare reviewed commit",
                resource_type="task",
                action="commit_prepare",
            ),
        )
        for principal in (actor, operator):
            app.state.identity_service.assign_permission(
                principal.actor_id,
                AssignPermissionRequest(
                    permission_id=permission.id,
                    effect="allow",
                    resource_type="task",
                    resource_id=iteration.task_id,
                ),
            )
        person = CommitPerson(
            name="Operator", email="fixture@example.invalid", timestamp=1796309601, timezone="-0500"
        )
        selection = CommitSelection(
            source_edit_record_id=iteration.editing_record_id,
            selection=("source.py", "new.py"),
            metadata=CommitMetadata(author=person, committer=person, message="Reviewed change\n"),
        )
        inspection = prep.inspection_plan(actor, context.workspace_id, selection)
        approved_inspection = prep.approve_inspection(
            operator,
            ApproveCommitInspection(
                **selection.model_dump(),
                workspace_id=context.workspace_id,
                expected_plan_hash=inspection.plan_hash,
            ),
        )
        preview = PreviewCommitPreparation(
            **selection.model_dump(),
            inspection_approval_id=approved_inspection.approval_id,
            expected_inspection_plan_hash=inspection.plan_hash,
        )
        proposed = prep.preview(actor, context.workspace_id, preview)
        approved = prep.approve(
            operator,
            ApproveNativeCommitPreparation(
                **preview.model_dump(),
                workspace_id=context.workspace_id,
                expected_plan_hash=proposed.plan_hash,
            ),
        )
        request = PrepareNativeCommitRequest(
            **preview.model_dump(),
            command_id="develop-preparation",
            expected_plan_hash=proposed.plan_hash,
            approval_id=approved.approval_id,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        args = (actor, context.workspace_id, authority, iteration.dispatch_id, mutation)
        policy = prep.workspace.policies.get("jarvis")
        primary = Path(policy.primary_root)
        index = primary / ".git/worktrees" / context.workspace_id / "index"
        ref = primary / ".git/refs/heads" / ("codex/" + context.workspace_id)
        git_before = (index.read_bytes(), ref.read_bytes())
        for change in (
            {"source_edit_record_id": "0" * 64},
            {"selection": ("source.py",)},
            {"worker_id": "foreign"},
            {"lease_token": "foreign"},
        ):
            with pytest.raises(DomainError) as error:
                service.prepare_commit(*args, request.model_copy(update=change))
            assert error.value.code == "DEVELOPMENT_COMMIT_LINEAGE_INVALID"
        with pytest.raises(DomainError):
            service.prepare_commit(operator, *args[1:], request)
        with pytest.raises(DomainError):
            service.prepare_commit(*args[:3], "foreign-dispatch", mutation, request)
        with pytest.raises(DomainError):
            service.prepare_commit(
                *args[:4], mutation.model_copy(update={"editing_record_id": "0" * 64}), request
            )
        service.settings.enabled = False
        with pytest.raises(DomainError) as error:
            service.prepare_commit(*args, request)
        assert error.value.code == "DEVELOPMENT_EXECUTION_DISABLED"
        service.settings.enabled = True
        with prep.repository.leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
        with pytest.raises(DomainError):
            service.prepare_commit(*args, request)
        with prep.repository.leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = False
        for identifier in (request.approval_id, request.inspection_approval_id):
            with prep.repository.leases._write() as session:
                row = session.get(AuditEventRow, identifier)
                original = deepcopy(row.payload)
                changed = deepcopy(original)
                changed["payload"]["expiresAt"] = (
                    datetime.now(UTC) - timedelta(seconds=1)
                ).isoformat()
                row.payload = changed
            with pytest.raises(DomainError):
                service.prepare_commit(*args, request)
            with prep.repository.leases._write() as session:
                session.get(AuditEventRow, identifier).payload = original
        (target / "source.py").write_bytes(b"changed after approval\n")
        with pytest.raises(DomainError):
            service.prepare_commit(*args, request)
        (target / "source.py").write_bytes(b"value = 2\n")
        with prep.repository.sessions() as session:
            assert not session.scalars(
                select(AuditEventRow).where(AuditEventRow.event_type == prep_module.PREPARED)
            ).all()
        original_handle = prep.runtime.handle_authorized

        def lost_ack(command, *more, **kwargs):
            result = original_handle(command, *more, **kwargs)
            if getattr(command, "state_reference", "").startswith("git-commit-preparation:"):
                raise RuntimeError("lost preparation acknowledgement")
            return result

        monkeypatch.setattr(prep.runtime, "handle_authorized", lost_ack)
        with pytest.raises(RuntimeError, match="lost preparation acknowledgement"):
            service.prepare_commit(*args, request)
        monkeypatch.setattr(prep.runtime, "handle_authorized", original_handle)
        pending = prep.read(actor, context.workspace_id, request.command_id)
        assert pending.state == "prepared" and len(calls) == 1
        assert (index.read_bytes(), ref.read_bytes()) == git_before
        restarted = create_app(database_url=app.state.settings.database_url)
        try:
            for key in (
                "self_build_enabled",
                "self_build_repositories_json",
                "self_build_git_executable",
                "self_build_git_sha256",
            ):
                setattr(restarted.state.settings, key, getattr(app.state.settings, key))
            restarted.state.remote_control_service = SimpleNamespace(
                access=RemoteControlAccess(
                    restarted.state.identity_service, operator.actor_id, SecretStr("x" * 48)
                )
            )
            restarted.state.development_executor = executor(restarted, provider)
            with TestClient(restarted, base_url="https://testserver") as api:
                path = f"/api/development/workspaces/{context.workspace_id}/iterations/{iteration.dispatch_id}/commit-preparation"
                body = {
                    "authority": authority.model_dump(mode="json"),
                    "mutation": mutation.model_dump(mode="json"),
                    "preparation": request.model_dump(mode="json"),
                }
                assert api.post(path, json=body).status_code == 401
                headers = {"X-Jarvis-Actor-Id": actor.actor_id}
                response = api.post(path, headers=headers, json=body)
                assert response.status_code == 200, response.text
                result = response.json()["data"]
                assert result["preparation"]["operation_id"] == pending.operation_id
                assert (
                    result["preparation"]["state"] == "checkpointed"
                    and result["git_commit_created"] is False
                )
                assert result["source_evidence"]["editing_record_id"] == iteration.editing_record_id
                assert authority.lease_token not in response.text
                assert api.post(path, headers=headers, json=body).json()["data"] == result
            assert len(calls) == 1 and (index.read_bytes(), ref.read_bytes()) == git_before
            with restarted.state.repository.session_factory() as session:
                events = session.scalars(
                    select(AuditEventRow).where(AuditEventRow.event_type == prep_module.PREPARED)
                ).all()
                outbox = session.scalars(
                    select(OutboxEventRow).where(OutboxEventRow.event_type == prep_module.PREPARED)
                ).all()
                assert (
                    len(events) == len(outbox) == 1
                    and events[0].sequence_number == outbox[0].sequence_number
                )
        finally:
            restarted.state.engine.dispose()


def local_worker(app, client):
    from app.development_agent.config import build_development_router
    from tests.test_local_development import local_configuration, planning_router

    settings = local_configuration(worker_enabled=True)
    router = build_development_router(settings, planning_router(client=client))
    return DevelopmentExecutor(app, settings, router)


async def approved_worker_preparation(development, native_approval_window):

    from app.models.git_commit import CommitMetadata, CommitPerson
    from app.models.git_commit_authorization import (
        ApproveCommitInspection,
        ApproveNativeCommitPreparation,
        CommitSelection,
        PrepareNativeCommitRequest,
        PreviewCommitPreparation,
    )

    app, actor, operator, authority, _, target, _, context = development
    assert callable(getattr(DevelopmentExecutor, "prepare_commit", None)), (
        "Missing development commit preparation"
    )
    from app.models.development_dispatch import DevelopmentLimits
    from tests.test_development_agent import proposal

    endpoint = "http://127.0.0.1:11434"
    calls = []
    manifest = "c" * 64
    coding_profile_sha256 = (
        await fixture_coding_profile(app, target, manifest)
        if context.task_id.startswith("task-improve-dev-")
        else None
    )

    def transport(request):
        if request.method == "GET" and request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "coding-model", "digest": manifest}]}
            )
        assert request.method == "POST" and request.url.path == "/api/chat"
        body = json.loads(request.content)
        assert body["model"] == "coding-model" and "tools" not in body
        if coding_profile_sha256:
            assert body["think"] is False
            assert body["options"]["temperature"] == 0.0
            assert body["format"]["properties"]["context_hash"]["enum"] == [context.context_hash]
        else:
            assert "think" not in body
            assert "temperature" not in body["options"]
            assert "enum" not in body["format"]["properties"]["context_hash"]
        assert authority.lease_token not in request.content.decode()
        assert context.context_hash in request.content.decode()
        assert "Add a reusable value accessor" in request.content.decode()
        if context.task_id.startswith("task-improve-dev-"):
            assert "recorded-improvement-evidence" in request.content.decode()
            assert evidence.reviewed_plan.result_hash in request.content.decode()
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "model": "coding-model",
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 200,
                "message": {"role": "assistant", "content": proposal(context).model_dump_json()},
            },
        )

    async with httpx.AsyncClient(
        base_url=endpoint, transport=httpx.MockTransport(transport), trust_env=False
    ) as provider:
        service = local_worker(app, provider)
        app.state.development_executor = service
        limits = DevelopmentLimits(
            provider="ollama",
            model="coding-model",
            local_endpoint=endpoint,
            coding_profile_sha256=coding_profile_sha256,
            completion_criteria=("The accessor returns the configured value.",),
            queued_for_worker=True,
            maximum_seconds=3600,
        )
        if coding_profile_sha256:
            with pytest.raises(DomainError) as missing:
                service.dispatches.preview(
                    actor,
                    context.workspace_id,
                    authority,
                    context.selection,
                    limits.model_copy(update={"coding_profile_sha256": None}),
                )
            assert missing.value.code == "DEVELOPMENT_CODING_QUALIFICATION_REQUIRED"
        args = (actor, context.workspace_id, authority, context.selection, limits)
        preview = service.dispatches.preview(*args)
        if context.task_id.startswith("task-improve-dev-"):
            evidence = preview.improvement_evidence
            assert evidence.reviewed_plan.development_task_id == context.task_id
            assert evidence.entry.task_id != context.task_id
        service.dispatches.admit(operator, *args, preview.plan_hash)
        iteration = await service.run_once(authority.worker_id, actor)
        assert iteration.state == "awaiting_source_approval"
        assert (target / "source.py").read_bytes() == b"value = 1\n"
        grant_editing(app, actor, operator, iteration.task_id)
        plan = service.mutations.preview(actor, iteration.editing_record_id)
        approval = service.mutations.approve(
            operator,
            ApproveSourceMutation(
                **native_approval_window,
                editing_record_id=iteration.editing_record_id,
                expected_plan_hash=plan.plan_hash,
            ),
        )
        mutation = ApplySourceMutation(
            editing_record_id=iteration.editing_record_id,
            expected_plan_hash=plan.plan_hash,
            approval_id=approval.approval_id,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        service.apply_approved(
            actor, context.workspace_id, authority, iteration.dispatch_id, mutation
        )
        prep = app.state.self_build_commit_service
        permission = app.state.identity_service.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key="self_build.git.commit.prepare",
                display_name="Prepare reviewed commit",
                resource_type="task",
                action="commit_prepare",
            ),
        )
        for principal in (actor, operator):
            app.state.identity_service.assign_permission(
                principal.actor_id,
                AssignPermissionRequest(
                    permission_id=permission.id,
                    effect="allow",
                    resource_type="task",
                    resource_id=iteration.task_id,
                ),
            )
        person = CommitPerson(
            name="Operator", email="fixture@example.invalid", timestamp=1796309601, timezone="-0500"
        )
        selection = CommitSelection(
            source_edit_record_id=iteration.editing_record_id,
            selection=("source.py", "new.py"),
            metadata=CommitMetadata(author=person, committer=person, message="Reviewed change\n"),
        )
        inspection = prep.inspection_plan(actor, context.workspace_id, selection)
        approved_inspection = prep.approve_inspection(
            operator,
            ApproveCommitInspection(
                **native_approval_window,
                **selection.model_dump(),
                workspace_id=context.workspace_id,
                expected_plan_hash=inspection.plan_hash,
            ),
        )
        preview = PreviewCommitPreparation(
            **selection.model_dump(),
            inspection_approval_id=approved_inspection.approval_id,
            expected_inspection_plan_hash=inspection.plan_hash,
        )
        proposed = prep.preview(actor, context.workspace_id, preview)
        approved = prep.approve(
            operator,
            ApproveNativeCommitPreparation(
                **native_approval_window,
                **preview.model_dump(),
                workspace_id=context.workspace_id,
                expected_plan_hash=proposed.plan_hash,
            ),
        )
        request = PrepareNativeCommitRequest(
            **preview.model_dump(),
            command_id="develop-preparation",
            expected_plan_hash=proposed.plan_hash,
            approval_id=approved.approval_id,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        service.prepare_commit(
            actor, context.workspace_id, authority, iteration.dispatch_id, mutation, request
        )
        return dict(
            app=app,
            actor=actor,
            operator=operator,
            authority=authority,
            target=target,
            context=context,
            service=service,
            iteration=iteration,
            preparation=request,
            calls=calls,
            provider=provider,
        )


# Two real native Git/B-journal cycles took 623 to 639 s on hosted Windows and
# crossed 900 s on slower runners. Keep the guard below the 1500 s CI watchdog.
# The workspace and inspection permissions start during fixture setup. Preserve
# the short original lease and all revocation checks throughout the longer test.
@pytest.mark.parametrize(
    "native_approval_window", [{"valid_for_seconds": 1500}], ids=["publication"]
)
@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.timeout(1350)
@pytest.mark.asyncio
async def test_approved_worker_commits_and_publishes_once_with_real_validation_journal(
    development, monkeypatch, native_approval_window
):
    from datetime import UTC, datetime
    from types import SimpleNamespace as NS

    from app.development_agent.native_queue import enqueue, preview_commit
    from app.development_agent.native_validation import configure_commit_validation
    from app.development_validation.evidence import ReceiptVerifier
    from app.github_publication import orchestrator
    from app.github_publication.git_https import GitHubPushHTTPS
    from app.github_publication.publisher_api import GitHubPublisherAPI
    from app.github_publication.service import PublicationService
    from app.github_publication.transport import RepositoryTarget
    from app.github_publication.validation_consumer import PublicationValidationConsumer
    from app.models.development_native import QueueDevelopmentCommit, QueueDevelopmentPublication
    from app.models.git_execution import (
        ApproveNativeCommitPlan,
        ExecuteNativeCommit,
        PreviewNativeCommit,
    )
    from app.models.publication_lifecycle import AdvancePublication, PublicationRequest
    from app.models.validation_journal import JournalRequest
    from app.self_build.commit_journal import NativeCommitJournal
    from tests.test_github_git_https import Broker
    from tests.test_github_git_protocol import packet, synthetic_advertisement
    from tests.test_validation_evidence import KEY as BKEY
    from tests.test_validation_evidence import receipt

    monkeypatch.setattr("app.development_agent.execution.resources_available", lambda _: True)
    c = NS(**await approved_worker_preparation(development, native_approval_window))
    app, actor, operator, authority, workspace = (
        c.app,
        c.actor,
        c.operator,
        c.authority,
        c.context.workspace_id,
    )
    service = c.service
    assert_fixture_accessor(c.target)

    def grant(key, action):
        permission = app.state.identity_service.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key=key, display_name=action, resource_type="task", action=action
            ),
        )
        for principal in (actor, operator):
            app.state.identity_service.assign_permission(
                principal.actor_id,
                AssignPermissionRequest(
                    permission_id=permission.id,
                    effect="allow",
                    resource_type="task",
                    resource_id=c.iteration.task_id,
                ),
            )

    grant("self_build.git.commit.create", "commit_create")
    grant("self_build.github.publish", "publish")
    native = app.state.self_build_native_commit_service
    body = PreviewNativeCommit(
        preparation_command_id=c.preparation.command_id,
        inspection_approval_id=c.preparation.inspection_approval_id,
        expected_inspection_plan_hash=c.preparation.expected_inspection_plan_hash,
    )
    plan = native.preview(actor, workspace, body)
    approval = native.approve(
        operator,
        ApproveNativeCommitPlan(
            **body.model_dump(),
            workspace_id=workspace,
            expected_plan_hash=plan.plan_hash,
            valid_for_seconds=3600,
        ),
    )
    execution = ExecuteNativeCommit(
        **body.model_dump(),
        command_id="worker-exact-commit",
        expected_plan_hash=plan.plan_hash,
        approval_id=approval.approval_id,
        worker_id=authority.worker_id,
        lease_token=authority.lease_token,
    )
    preview = preview_commit(
        service, actor, workspace, authority, c.iteration.dispatch_id, execution
    )
    selection = QueueDevelopmentCommit(
        authority=authority,
        execution_actor_id=actor.actor_id,
        execution=execution,
        validation_journal_id=preview.journal_id,
        validation_execution_plan_hash=preview.validation.execution_plan_hash,
    )
    with pytest.raises(DomainError):
        enqueue(service, actor, actor, workspace, c.iteration.dispatch_id, selection, kind="commit")
    real_ack = service.dispatches.runtime.handle_authorized

    def lost_queue_ack(command, *args, **kwargs):
        result = real_ack(command, *args, **kwargs)
        if (
            getattr(command, "checkpoint_metadata", {}).get("schemaName")
            == "development-native-queue-1"
        ):
            raise RuntimeError("lost queue acknowledgement")
        return result

    monkeypatch.setattr(service.dispatches.runtime, "handle_authorized", lost_queue_ack)
    with pytest.raises(RuntimeError, match="lost queue acknowledgement"):
        enqueue(
            service, operator, actor, workspace, c.iteration.dispatch_id, selection, kind="commit"
        )
    monkeypatch.setattr(service.dispatches.runtime, "handle_authorized", real_ack)
    queued = enqueue(
        service, operator, actor, workspace, c.iteration.dispatch_id, selection, kind="commit"
    )
    assert authority.lease_token not in queued.model_dump_json()
    from fastapi.testclient import TestClient

    from app.development_agent.router import operator_router

    app.include_router(operator_router)
    queue_path = f"/api/remote/development/workspaces/{workspace}/iterations/{c.iteration.dispatch_id}/native-commit/queue"
    with TestClient(app, base_url="https://testserver") as client:
        assert client.post(queue_path, json=selection.model_dump(mode="json")).status_code == 401
        replay = client.post(
            queue_path,
            json=selection.model_dump(mode="json"),
            headers={"Authorization": "Bearer " + "x" * 48},
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["data"] == queued.model_dump(mode="json")
        assert authority.lease_token not in replay.text

        validation_path = queue_path.removesuffix("queue") + "validation/approve"
        validation_body = {
            "queue_id": queued.queue_id,
            "expected_execution_plan_hash": preview.validation.execution_plan_hash,
        }
        operator_headers = {"Authorization": "Bearer " + "x" * 48}
        assert client.post(validation_path, json=validation_body).status_code == 401
        wrong_actor = client.post(
            validation_path,
            json=validation_body,
            headers={**operator_headers, "X-Jarvis-Actor-Id": actor.actor_id},
        )
        assert wrong_actor.status_code == 403
        for field in validation_body:
            rejected = client.post(
                validation_path,
                json={**validation_body, field: "0" * 64},
                headers=operator_headers,
            )
            assert rejected.status_code == 409, rejected.text
            assert rejected.json()["error"]["code"] == "DEVELOPMENT_NATIVE_VALIDATION_CONFLICT"
        preview_path = validation_path.removesuffix("approve") + "preview"
        choice = {"queue_id": queued.queue_id}
        assert client.post(preview_path, json=choice).status_code == 401
        viewed = client.post(preview_path, json=choice, headers=operator_headers)
        assert viewed.status_code == 200
        assert viewed.json()["data"] == preview.validation.model_dump(mode="json")
        for invalid in (0, 3601, True, "300"):
            assert (
                client.post(
                    validation_path,
                    json={**validation_body, "valid_for_seconds": invalid},
                    headers=operator_headers,
                ).status_code
                == 422
            )
        approval_started = datetime.now(UTC)
        response = client.post(validation_path, json=validation_body, headers=operator_headers)
        assert response.status_code == 200, response.text
        assert authority.lease_token not in response.text
        from app.db.models import AuditEventRow
        from app.models.validation_journal import JournalApproval

        source_approval = JournalApproval.model_validate(response.json()["data"])
        assert source_approval.workspace_id == workspace
        assert source_approval.plan == preview.validation
        assert source_approval.approved_by == operator.actor_id
        assert (
            300
            <= (source_approval.expires_at - approval_started).total_seconds()
            <= (datetime.now(UTC) - approval_started).total_seconds() + 300
        )
        with app.state.repository.session_factory() as session:
            event = session.get(AuditEventRow, source_approval.approval_id)
            assert event.event_type == "development_validation.approved"
            assert event.actor == operator.actor_id
            assert event.task_id == queued.task_id
    _check_supervised_queue(app, actor, operator, queued, source_approval, authority, monkeypatch)
    for _ in range(5):
        assert await service.run_once(authority.worker_id, actor) is None
    assert not (c.target / ".git").is_dir()
    # The actual B journal authenticates deterministic guest-boundary receipts.
    journal = configure_commit_validation(
        app,
        receipt_verifier=ReceiptVerifier({("fixture", "key-1"): BKEY}),
        verified_boundary_guard=lambda: None,
    )
    checked = journal.preview(actor, workspace)
    assert checked == preview.validation

    def prepare_validation(expected):
        approved = journal.approve(
            operator, workspace, expected.execution_plan_hash, valid_for_seconds=3600
        )
        request = JournalRequest(
            expected_plan_hash=expected.execution_plan_hash,
            approval_id=approved.approval_id,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        return request, journal.prepare(actor, workspace, request)

    from app.validation_runner.source_transfer import NativeValidationTransfer, receive_payload

    initial = prepare_validation(checked)
    transfer = NativeValidationTransfer(journal_service=journal, reader=journal.state_reader)
    capsule, payload = transfer.freeze(actor, workspace, initial[0], initial[1].intent.journal_id)
    assert capsule.owner == initial[1].intent.owner
    assert capsule.execution_plan == checked
    records = receive_payload(capsule, payload, authority_check=lambda: None)
    assert all((c.target / path).read_bytes() == content for path, _, content in records)
    from app.validation_runner.collector import NativeIntegrityCollector

    # Guest results remain fixtures. Source freeze and native integrity use real Git.
    native_reader = journal.state_reader
    state = [checked.code_state]
    journal.state_reader = lambda row, session: state[0]

    def finish_validation(expected, prepared=None):
        request, snapshot = prepared if prepared is not None else prepare_validation(expected)
        for index, command in enumerate(expected.commands):
            command_id = f"fixture-{expected.execution_plan_hash[:16]}-{index}"
            snapshot = journal.advance(
                actor,
                workspace,
                request,
                snapshot.intent.journal_id,
                expected_sequence=snapshot.sequence,
                kind="step_intent",
                gate=command.gate,
                command_run_id=command_id,
            )
            snapshot = journal.advance(
                actor,
                workspace,
                request,
                snapshot.intent.journal_id,
                expected_sequence=snapshot.sequence,
                kind="step_started",
                gate=command.gate,
                command_run_id=command_id,
            )
            if command.gate == "repository_integrity":
                with monkeypatch.context() as evidence_fixture:
                    # Keep the fixture's inexpensive journal state reads. The integrity
                    # collector separately captures and verifies the real pinned Git state.
                    evidence_fixture.setattr(journal, "state_reader", native_reader)
                    evidence_fixture.setattr(type(native_reader), "__call__", lambda *_: state[0])
                    snapshot = journal.measure_native_integrity(
                        actor,
                        workspace,
                        request,
                        snapshot.intent.journal_id,
                        collector=NativeIntegrityCollector(
                            reader=native_reader,
                            collector_id="fixture",
                            key_id="key-1",
                            key_provider=lambda: BKEY,
                            authority_check=lambda: None,
                        ),
                    )
                assert snapshot.steps[-1].receipt.measurement.native_observation_digest
                continue
            started = datetime.now(UTC)
            signed = receipt(
                expected,
                command,
                task_id=c.iteration.task_id,
                runtime_run_id=c.iteration.runtime_run_id,
                attempt_id=c.iteration.attempt_id,
                command_run_id=command_id,
                started_at=started,
                finished_at=started,
                resources={"wall_time_ms": 0},
            )
            snapshot = journal.advance(
                actor,
                workspace,
                request,
                snapshot.intent.journal_id,
                expected_sequence=snapshot.sequence,
                kind="step_result",
                gate=command.gate,
                command_run_id=command_id,
                receipt=signed,
            )
        return journal.advance(
            actor,
            workspace,
            request,
            snapshot.intent.journal_id,
            expected_sequence=snapshot.sequence,
            kind="finalized",
        )

    for _ in range(5):
        assert await service.run_once(authority.worker_id, actor) is None
    with app.state.repository.session_factory() as session:
        assert not session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == "development.native.attempted")
        ).all()
    evidence = finish_validation(checked, initial)
    assert evidence.intent.journal_id == preview.journal_id
    # Revocation inside the real receipt/source guard must prevent the next effect.
    journal_consumer = app.state.development_commit_validation_consumer

    def pause_during_verification():
        service.settings.worker_enabled = False

    journal_consumer.boundary_guard = pause_during_verification
    assert await service.run_once(authority.worker_id, actor) is None
    service.settings.worker_enabled = True
    journal_consumer.boundary_guard = lambda: None
    with app.state.repository.session_factory() as session:
        assert not session.scalars(
            select(AuditEventRow).where(AuditEventRow.event_type == "development.native.attempted")
        ).all()
    # The actual Git stage must renew its original short lease while it runs.
    from datetime import timedelta

    from app.db.models import TaskLeaseRow

    app.state.settings.autonomous_worker_lease_seconds = 60
    with native.repository.leases._write() as session:
        session.get(TaskLeaseRow, c.iteration.task_id).expires_at = datetime.now(UTC) + timedelta(
            seconds=15
        )
    # Lose the final native acknowledgement after actual owned ref movement.
    from app.self_build.commit_completion import FINISHED

    native_event = native.preparation.git.event

    def lose_commit_ack(session, row, owner, kind, payload):
        if kind == FINISHED:
            raise RuntimeError("lost native commit acknowledgement")
        return native_event(session, row, owner, kind, payload)

    monkeypatch.setattr(native.preparation.git, "event", lose_commit_ack)
    with pytest.raises(RuntimeError, match="lost native commit acknowledgement"):
        await service.run_once(authority.worker_id, actor)
    monkeypatch.setattr(native.preparation.git, "event", native_event)
    assert (
        NativeCommitJournal(native).read(actor, workspace, execution.command_id).state
        == "committed"
    )
    restarted_apps = []

    def restart_pipeline():
        nonlocal app, service, native, journal, native_reader
        from app.main import create_app
        from app.remote_control.access import RemoteControlAccess

        app = create_app(database_url=c.app.state.settings.database_url)
        restarted_apps.append(app)
        for key in (
            "self_build_enabled",
            "self_build_repositories_json",
            "self_build_git_executable",
            "self_build_git_sha256",
        ):
            setattr(app.state.settings, key, getattr(c.app.state.settings, key))
        app.state.remote_control_service = NS(
            access=RemoteControlAccess(
                app.state.identity_service, operator.actor_id, SecretStr("x" * 48)
            )
        )
        service = local_worker(app, c.provider)
        app.state.development_executor = service
        native = app.state.self_build_native_commit_service
        journal = configure_commit_validation(
            app,
            receipt_verifier=ReceiptVerifier({("fixture", "key-1"): BKEY}),
            verified_boundary_guard=lambda: None,
        )
        native_reader = journal.state_reader
        journal.state_reader = lambda row, session: state[0]

    restart_pipeline()
    committed = await service.run_once(authority.worker_id, actor)
    assert committed.state == "checkpointed"
    assert NativeCommitJournal(native).read(actor, workspace, execution.command_id) == committed
    # The unavailable physical B producer below is a synchronous signed-receipt
    # fixture; restore its original long fixture lease outside native execution.
    with native.repository.leases._write() as session:
        lease = session.get(TaskLeaseRow, c.iteration.task_id)
        assert lease.lease_token == authority.lease_token
        lease.expires_at = datetime.now(UTC) + timedelta(seconds=3600)
    assert await service.run_once(authority.worker_id, actor) is None
    from app.development_agent.native_validation import capture
    from app.development_validation.evidence import build_execution_plan

    state[0] = capture(app, actor, workspace, execution)
    post = finish_validation(build_execution_plan(state[0], boundary="publication"))
    consumer = PublicationValidationConsumer(service=journal, verified_boundary_guard=lambda: None)
    publication = PublicationService(
        native,
        target=RepositoryTarget(123, "example", "jarvis", "main", "codex/"),
        publisher_ids=(42,),
        validation=consumer,
        broker=Broker(),
        hosted_ci_guard=lambda: None,
    )
    app.state.github_publication_service = publication
    pubplan = publication.preview(actor, workspace, execution.command_id, post.intent.journal_id)
    approved = publication.approve(
        operator, pubplan, expected_plan_hash=pubplan.plan_hash, valid_for_seconds=3600
    )
    pubrequest = PublicationRequest(
        command_id="worker-exact-publication",
        expected_plan_hash=pubplan.plan_hash,
        approval_id=approved["approval_id"],
        worker_id=authority.worker_id,
        lease_token=authority.lease_token,
    )
    enqueue(
        service,
        operator,
        actor,
        workspace,
        c.iteration.dispatch_id,
        QueueDevelopmentPublication(
            authority=authority,
            execution_actor_id=actor.actor_id,
            publication=AdvancePublication(plan=pubplan, execution=pubrequest),
        ),
        kind="publication",
    )
    remote, prs, counts = [None], [], {"git": 0, "pr": 0}

    def github(request):
        path = request.url.path
        if path == "/repos/example/jarvis":
            return httpx.Response(200, json={"id": 123, "full_name": "example/jarvis"})
        if path == "/user":
            return httpx.Response(200, json={"id": 42})
        if path == "/repos/example/jarvis/branches/main":
            return httpx.Response(
                200, json={"name": "main", "commit": {"sha": pubplan.approved_base_sha}}
            )
        if path.startswith("/repos/example/jarvis/git/ref/heads/"):
            return (
                httpx.Response(404, json={})
                if remote[0] is None
                else httpx.Response(
                    200,
                    json={
                        "ref": "refs/heads/" + pubplan.branch,
                        "object": {"sha": remote[0], "type": "commit"},
                    },
                )
            )
        if path.endswith("/info/refs"):
            return httpx.Response(
                200,
                content=synthetic_advertisement(refs={"refs/heads/main": pubplan.parent_sha}),
                headers={"content-type": "application/x-git-receive-pack-advertisement"},
            )
        if path.endswith("/git-receive-pack"):
            counts["git"] += 1
            remote[0] = pubplan.commit_sha
            return httpx.Response(
                200,
                content=packet(b"unpack ok\n")
                + packet(("ok refs/heads/" + pubplan.branch + "\n").encode())
                + b"0000",
                headers={"content-type": "application/x-git-receive-pack-result"},
            )
        if path == "/repos/example/jarvis/pulls" and request.method == "GET":
            return httpx.Response(200, json=prs)
        if path == "/repos/example/jarvis/pulls" and request.method == "POST":
            counts["pr"] += 1
            body = json.loads(request.content)
            prs.append(
                dict(
                    number=7,
                    state="open",
                    draft=True,
                    merged_at=None,
                    title=body["title"],
                    body=body["body"],
                    user={"id": 42},
                    head={"ref": pubplan.branch, "sha": pubplan.commit_sha, "repo": {"id": 123}},
                    base={"ref": "main", "sha": pubplan.approved_base_sha, "repo": {"id": 123}},
                    html_url="https://github.com/example/jarvis/pull/7",
                )
            )
            raise httpx.ReadError("lost PR acknowledgement", request=request)
        if path == "/repos/example/jarvis/pulls/7":
            return httpx.Response(200, json=prs[0])
        raise AssertionError("unexpected fixture endpoint")

    transport = httpx.MockTransport(github)
    monkeypatch.setattr(
        orchestrator,
        "GitHubPushHTTPS",
        lambda *a, **k: GitHubPushHTTPS(*a, **k, transport=transport),
    )
    monkeypatch.setattr(
        orchestrator,
        "GitHubPublisherAPI",
        lambda *a, **k: GitHubPublisherAPI(*a, **k, transport=transport),
    )
    first = await service.run_once(authority.worker_id, actor)
    assert first.state == "blocked" and counts == {"git": 1, "pr": 1}
    restart_pipeline()
    publication = PublicationService(
        native,
        target=RepositoryTarget(123, "example", "jarvis", "main", "codex/"),
        publisher_ids=(42,),
        validation=PublicationValidationConsumer(
            service=journal, verified_boundary_guard=lambda: None
        ),
        broker=Broker(),
        hosted_ci_guard=lambda: None,
    )
    app.state.github_publication_service = publication
    real_runtime = service.dispatches.runtime.handle_authorized

    def lost_review_ack(command, *args, **kwargs):
        result = real_runtime(command, *args, **kwargs)
        if getattr(command, "reason_code", None) == "development_pull_request_review_required":
            raise RuntimeError("lost review pause acknowledgement")
        return result

    monkeypatch.setattr(service.dispatches.runtime, "handle_authorized", lost_review_ack)
    with pytest.raises(RuntimeError, match="lost review pause acknowledgement"):
        await service.run_once(authority.worker_id, actor)
    monkeypatch.setattr(service.dispatches.runtime, "handle_authorized", real_runtime)
    from app.github_publication.journal import PublicationJournal
    from app.self_build.policy import digest

    operation_id = "publication-" + digest(
        dict(task=pubplan.task_id, workspace=pubplan.workspace_id, command=pubrequest.command_id)
    )
    second = PublicationJournal(publication).read(actor, workspace, operation_id)
    assert second.state == "pr_created" and second.pr_number == 7
    assert (
        service.dispatches.runtime.read_run_authorized(c.iteration.runtime_run_id, actor).state
        == "pause_requested"
    )
    restart_pipeline()
    from app.development_agent.execution import REVIEW_HANDOFF_CONFIRMED

    assert await service.run_once(authority.worker_id, actor) is REVIEW_HANDOFF_CONFIRMED
    app.state.repository.reload()
    reviewed = app.state.repository.tasks[c.iteration.task_id]
    assert reviewed.id == development[-1].task_id == pubplan.task_id
    assert reviewed.request == "Add a reusable value accessor that returns the configured value."
    assert reviewed.status == "under_review"
    assert reviewed.result == "publication:" + second.operation_id
    runtime_snapshot = service.dispatches.runtime.read_run_authorized(
        c.iteration.runtime_run_id, actor
    )
    assert runtime_snapshot.state == "paused"
    assert counts == {"git": 1, "pr": 1} and len(c.calls) == 1
    assert await service.run_once(authority.worker_id, actor) is None
    await finish_scheduled_cycle(app, operator, workspace, operation_id, reviewed)
    assert counts == {"git": 1, "pr": 1}
    for restarted in restarted_apps:
        restarted.state.engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["renew", "worker", "cancel"])
async def test_native_monitor_preserves_original_lease_and_waits_for_gate_settlement(
    development, monkeypatch, mode
):
    from datetime import UTC, datetime, timedelta
    from threading import Event
    from types import SimpleNamespace

    from app.db.models import TaskLeaseRow
    from app.development_agent import native_queue

    app, actor, operator, authority, _, target, _, context = development
    grant_editing(app, actor, operator)
    _, root = admit(development, queued_for_worker=True, maximum_seconds=3600)
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json=output(request))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as provider:
        service = executor(app, provider)
        await service.execute(
            actor,
            context.workspace_id,
            authority,
            context.selection,
            "queued-" + root.plan.plan_hash,
        )
        service.settings.worker_enabled = True
        service.monitor_interval_seconds = 0.03
        lease_seconds = 30 if mode == "renew" else 15
        app.state.settings.autonomous_worker_lease_seconds = lease_seconds
        entered, revoked, release, settled = Event(), Event(), Event(), Event()
        renewal_armed, renewed = Event(), Event()
        if mode != "renew":
            # An expired lease must not obscure the independent stop signal.
            with service.dispatches.repository.leases._write() as session:
                session.get(TaskLeaseRow, root.plan.task_id).expires_at = datetime.now(
                    UTC
                ) + timedelta(seconds=lease_seconds)

        # This test owns a blocking native-boundary fixture, with no Git/network
        # effect or permissive production validation consumer. Exact stage
        # approval checks are exercised by the separate real pipeline case.
        def fixture_renew(owner, principal, workspace, original, dispatch):
            if mode == "renew" and not renewal_armed.is_set():
                return
            checked, _ = owner.check(principal, workspace, original, dispatch, advancing=False)
            if not owner.settings.worker_enabled or not checked.plan.limits.queued_for_worker:
                raise DomainError("DEVELOPMENT_WORKER_DISABLED", "Paused", 409)
            owner.dispatches.repository.leases.renew_lease(
                checked.plan.task_id,
                original.worker_id,
                original.lease_token,
                min(lease_seconds, int(owner.dispatches.remaining_seconds(checked))),
            )
            renewed.set()

        monkeypatch.setattr(native_queue, "renew_queued", fixture_renew, raising=False)

        def gate(owner, principal, workspace, original, dispatch):
            entered.set()
            try:
                while not release.wait(0.015):
                    stopped = getattr(owner, "_native_stop", None)
                    if stopped is not None and stopped.get() is not None and stopped.get().is_set():
                        revoked.set()
                        release.wait(2)
                        return None
                    app.state.task_leases.assert_current(
                        root.plan.task_id, original.worker_id, original.lease_token
                    )
                return SimpleNamespace(state="fixture-completed")
            finally:
                settled.set()

        monkeypatch.setattr(native_queue, "advance_queued", gate)
        monkeypatch.setattr("app.development_agent.execution.resources_available", lambda _: True)
        running = asyncio.create_task(service.run_once(authority.worker_id, actor))
        try:
            assert await asyncio.to_thread(entered.wait, 30 if mode == "renew" else 3)
            if mode == "renew":
                # Start the short lease once the gate is active. Use less than
                # half of the renewal duration, as the native monitor requires.
                short_lease_seconds = lease_seconds / 3
                with service.dispatches.repository.leases._write() as session:
                    lease = session.get(TaskLeaseRow, root.plan.task_id)
                    short_expiry = datetime.now(UTC) + timedelta(seconds=short_lease_seconds)
                    lease.expires_at = short_expiry
                renewal_armed.set()
                assert await asyncio.to_thread(renewed.wait, short_lease_seconds)
                remaining = (short_expiry - datetime.now(UTC)).total_seconds()
                await asyncio.sleep(max(0, remaining) + 0.05)
                assert datetime.now(UTC) > short_expiry and not running.done()
                current = app.state.task_leases.assert_current(
                    root.plan.task_id, authority.worker_id, authority.lease_token
                )
                assert current.expiresAt.replace(tzinfo=UTC) > short_expiry
                assert current.leaseToken == authority.lease_token
                release.set()
                result = await running
                assert result.state == "fixture-completed"
            else:
                if mode == "worker":
                    service.settings.worker_enabled = False
                else:
                    running.cancel()
                assert await asyncio.to_thread(revoked.wait, 3)
                assert not running.done(), (
                    "Native thread must settle before returning or rescanning"
                )
                release.set()
                if mode == "cancel":
                    with pytest.raises(asyncio.CancelledError):
                        await running
                else:
                    assert await running is None
            assert settled.is_set() and len(calls) == 1
            assert (target / "source.py").read_bytes() == b"value = 1\n"
        finally:
            release.set()
            await asyncio.gather(running, return_exceptions=True)


async def prepare_native_pr_handoff_boundary(development, monkeypatch, lost_ack=False):
    from types import SimpleNamespace as NS

    from app.db.models import OutboxEventRow, TaskLeaseRow
    from app.development_agent.native_queue import (
        QUEUED,
        acknowledge,
        confirm_review_handoffs,
        review_handoff,
    )
    from app.github_publication.journal import PublicationJournal
    from app.main import create_app
    from app.models.development_native import NativeQueueSelection
    from app.models.publication_lifecycle import PublicationPlan, PublicationRequest
    from app.self_build.policy import digest
    from tests.test_publication_lifecycle import plan as sample_plan

    app, actor, operator, authority, _, target, _, context = development
    grant_editing(app, actor, operator)
    _, root = admit(development, queued_for_worker=True, maximum_seconds=3600)
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json=output(request))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as provider:
        service = executor(app, provider)
        service.settings.worker_enabled = True
        app.state.development_executor = service
        iteration = await service.execute(
            actor,
            context.workspace_id,
            authority,
            context.selection,
            "queued-" + root.plan.plan_hash,
        )
        payload = sample_plan().model_dump(mode="json", exclude={"plan_hash"})
        payload.update(
            task_id=root.plan.task_id,
            workspace_id=context.workspace_id,
            actor_id=actor.actor_id,
            runtime_run_id=root.plan.runtime_run_id,
            attempt_id=root.plan.attempt_id,
        )
        plan = PublicationPlan(**payload, plan_hash=digest(payload))
        request = PublicationRequest(
            command_id="review-boundary-fixture",
            expected_plan_hash=plan.plan_hash,
            approval_id="publication-boundary-fixture",
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        raw = dict(
            schema_version="1.0",
            kind="publication",
            supersedes_queue_id=None,
            task_id=root.plan.task_id,
            workspace_id=context.workspace_id,
            dispatch_id=iteration.dispatch_id,
            actor_id=actor.actor_id,
            queued_by=operator.actor_id,
            runtime_run_id=root.plan.runtime_run_id,
            attempt_id=root.plan.attempt_id,
            root_plan_hash=root.plan.plan_hash,
            editing_record_id=iteration.editing_record_id,
            editing_plan_hash=iteration.editing_plan_hash,
            refs=request.model_dump(mode="json", exclude={"lease_token"}),
            validation_journal_id=plan.validation_journal_id,
            validation_execution_plan_hash=plan.validation_execution_plan_hash,
        )
        queued = NativeQueueSelection(**raw, queue_id=digest(raw))
        with service.dispatches.repository.leases._write() as session:
            row, *_ = service.dispatches.creation.fence(
                actor, context.workspace_id, authority, session
            )
            service.dispatches.creation.git.event(
                session, row, operator, QUEUED, dict(selection=queued.model_dump(mode="json"))
            )
        acknowledge(service, actor, authority, queued)

        # C receipt protocol fixture only: no Git/guest/network effect or production
        # authority is claimed here. The separate real pipeline case exercises those
        # effects. This boundary keeps the actual SQLite/runtime/RBAC/checkpoints.
        def live(principal, selected, approved, session):
            assert selected == request and approved == plan
            row, *_ = service.dispatches.creation.fence(
                principal, context.workspace_id, authority, session
            )
            return row

        configured = NS(native=app.state.self_build_native_commit_service, live=live)
        app.state.github_publication_service = configured
        journal = PublicationJournal(configured)
        operation_id = "publication-" + digest(
            dict(task=plan.task_id, workspace=plan.workspace_id, command=request.command_id)
        )
        snapshot = None
        for kind, evidence in [
            ("prepared", {}),
            ("push_intent", {"request_digest": "1" * 64}),
            ("pushed", {}),
            ("pr_intent", {"request_digest": "2" * 64}),
            ("pr_created", {"pr_number": 7, "pr_url": "https://github.com/example/jarvis/pull/7"}),
        ]:
            snapshot = journal.append(
                actor,
                request,
                operation_id,
                plan,
                kind,
                lambda **kwargs: None,
                expected=snapshot,
                **evidence,
            )
            snapshot = journal.acknowledge(actor, request, snapshot, lambda **kwargs: None)
        real = service.dispatches.runtime.handle_authorized

        def lose(command, *args, **kwargs):
            result = real(command, *args, **kwargs)
            if getattr(command, "reason_code", None) == "development_pull_request_review_required":
                raise RuntimeError("lost native review request acknowledgement")
            return result

        if lost_ack:
            monkeypatch.setattr(service.dispatches.runtime, "handle_authorized", lose)
            with pytest.raises(RuntimeError, match="lost native review request acknowledgement"):
                review_handoff(service, actor, authority, queued, snapshot)
            monkeypatch.setattr(service.dispatches.runtime, "handle_authorized", real)
            assert (
                service.dispatches.runtime.read_run_authorized(
                    root.plan.runtime_run_id, actor
                ).state
                == "pause_requested"
            )
        else:
            assert review_handoff(service, actor, authority, queued, snapshot) == snapshot
        app.state.repository.reload()
        assert app.state.repository.tasks[root.plan.task_id].status == "under_review"
        assert app.state.repository.tasks[root.plan.task_id].result == "publication:" + operation_id
        with app.state.repository.session_factory() as session:
            assert session.get(TaskLeaseRow, root.plan.task_id) is None
            assert (
                len(
                    session.scalars(
                        select(AuditEventRow).where(
                            AuditEventRow.event_type == "task.review_required"
                        )
                    ).all()
                )
                == 1
            )
            assert (
                len(
                    session.scalars(
                        select(OutboxEventRow).where(
                            OutboxEventRow.event_type == "task.review_required"
                        )
                    ).all()
                )
                == 1
            )
        restarted = create_app(database_url=app.state.settings.database_url)
        try:
            restarted_service = executor(restarted, provider)
            restarted.state.development_executor = restarted_service
            confirm_review_handoffs(restarted_service, authority.worker_id, actor)
            assert (
                restarted_service.dispatches.runtime.read_run_authorized(
                    root.plan.runtime_run_id, actor
                ).state
                == "paused"
            )
            confirm_review_handoffs(restarted_service, authority.worker_id, actor)
            from app.development_agent.coordination import development_capacity_status

            assert (
                development_capacity_status(
                    restarted.state.repository.session_factory, 1
                ).admittedTasks
                == 1
            )
        finally:
            restarted.state.engine.dispose()
        assert len(calls) == 1 and (target / "source.py").read_bytes() == b"value = 1\n"


@pytest.mark.asyncio
@pytest.mark.parametrize("lost_ack", [False, True])
async def test_native_pr_handoff_uses_actual_pause_contracts_and_no_lease_restart(
    development, monkeypatch, lost_ack
):
    await prepare_native_pr_handoff_boundary(development, monkeypatch, lost_ack)


def assert_fixture_accessor(target):
    """Run a real assertion on the exact known fixture bytes, outside the Git scope."""
    import subprocess
    import sys
    from pathlib import Path
    from tempfile import TemporaryDirectory

    expected = {
        "source.py": b"value = 2\n",
        "new.py": b"from source import value\n\ndef current_value():\n    return value\n",
    }
    with TemporaryDirectory(prefix="jarvis-accessor-test-") as temporary:
        root = Path(temporary)
        for name, expected_bytes in expected.items():
            changed = (target / name).read_bytes()
            assert changed == expected_bytes
            (root / name).write_bytes(changed)
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                "-E",
                "-S",
                "-c",
                "from new import current_value; assert current_value() == 2",
            ],
            cwd=root,
            check=False,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert result.returncode == 0, result.stderr


async def fixture_coding_profile(app, target, manifest, *, model="coding-model"):
    from hashlib import sha256

    from app.model_qualification.runner import run_fixture_qualification

    (fixture,) = await run_fixture_qualification(
        personas=("fixture-model/qualified",), roles=["coding"]
    )
    # The installed model identity and transport are both synthetic here.
    profile = fixture.model_dump(mode="json") | {
        "inference_mode": "installed_local",
        "warnings": [],
        "provider": "ollama",
        "model": model,
        "run": {"local_model_digest": manifest},
    }
    contents = json.dumps(profile).encode()
    profile_sha = sha256(contents).hexdigest()
    app.state.settings.data_directory = target.parent.parent
    directory = app.state.settings.data_directory / "model-qualification"
    directory.mkdir(exist_ok=True)
    (directory / f"{profile_sha}.json").write_bytes(contents)
    return profile_sha


@pytest.mark.asyncio
@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("defect", ["changed_manifest", "revoked_approval"])
async def test_changed_coding_manifest_or_revocation_blocks_physical_development_request(
    development, monkeypatch, defect
):
    from app.model_providers.ollama import OllamaProvider
    from app.models.development_dispatch import DevelopmentLimits

    app, actor, operator, authority, _, target, _, context = development
    endpoint = "http://127.0.0.1:11434"
    profile_sha = await fixture_coding_profile(app, target, "c" * 64)
    profile_path = target.parent.parent / "model-qualification" / f"{profile_sha}.json"
    if defect == "revoked_approval":
        approved = profile_path.parent / "approved" / "coding" / profile_path.name
        approved.parent.mkdir(parents=True)
        profile_path.rename(approved)
        read_digest = OllamaProvider.local_model_digest

        async def revoke_during_lookup(provider, model):
            manifest = await read_digest(provider, model)
            approved.unlink()
            return manifest

        monkeypatch.setattr(OllamaProvider, "local_model_digest", revoke_during_lookup)

    monkeypatch.setattr("app.development_agent.execution.resources_available", lambda _: True)

    def catalog(request):
        assert request.method == "GET" and request.url.path == "/api/tags"
        manifest = "d" * 64 if defect == "changed_manifest" else "c" * 64
        return httpx.Response(200, json={"models": [{"name": "coding-model", "digest": manifest}]})

    async with httpx.AsyncClient(
        base_url=endpoint, transport=httpx.MockTransport(catalog), trust_env=False
    ) as client:
        service = local_worker(app, client)
        limits = DevelopmentLimits(
            provider="ollama",
            model="coding-model",
            local_endpoint=endpoint,
            coding_profile_sha256=profile_sha,
            completion_criteria=("The accessor returns the configured value.",),
            queued_for_worker=True,
        )
        args = (actor, context.workspace_id, authority, context.selection, limits)
        preview = service.dispatches.preview(*args)
        service.dispatches.admit(operator, *args, preview.plan_hash)
        with pytest.raises(DomainError) as refused:
            await service.run_once(authority.worker_id, actor)
        assert refused.value.code == "DEVELOPMENT_CODING_QUALIFICATION_REQUIRED"
        assert (target / "source.py").read_bytes() == b"value = 1\n"
        assert not (target / "new.py").exists()
        assert await service.run_once(authority.worker_id, actor) is None


async def finish_scheduled_cycle(app, reviewer, workspace, publication_id, reviewed_task):
    from datetime import UTC, datetime, timedelta

    from app.autonomous_worker.provisioning import _find_permission
    from tests.test_improvement_schedule import scheduler_after_development
    from tests.test_native_publication_review import command_from_item

    for permission_key in ("results.read", "results.review"):
        permission = _find_permission(app.state.identity_service, permission_key)
        app.state.identity_service.assign_permission(
            reviewer.actor_id,
            AssignPermissionRequest(
                permission_id=permission.id,
                effect="allow",
                resource_type="task",
                resource_id=reviewed_task.id,
            ),
        )
    now = datetime(2026, 10, 27, 12, tzinfo=UTC)
    scheduler = scheduler_after_development(app, reviewed_task.id, now)
    pending = await scheduler.tick(now)
    assert pending.outcome == "blocked" and pending.task_id is None

    reviews = app.state.native_publication_review_service
    item = reviews.preview(reviewer, workspace, publication_id)
    command = command_from_item(item, reviewer)
    receipt = reviews.decide(reviewer, command)
    assert receipt.decision == "accept" and not receipt.automatic_merge_allowed
    assert reviews.decide(reviewer, command) == receipt
    assert app.state.repository.get_task_durable(reviewed_task.id).status == "completed"

    unchanged = await scheduler.tick(now + timedelta(hours=1))
    assert unchanged.outcome == "blocked" and unchanged.task_id is None
    next_work = await scheduler.tick(now + timedelta(hours=2))
    assert next_work.outcome == "selected"
    assert next_work.task_id not in {reviewed_task.id, reviewed_task.parentTaskId}


@pytest.mark.asyncio
@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
async def test_ranked_coding_preview_pins_the_only_current_model(development, monkeypatch):
    from app.development_agent.config import build_development_router
    from app.models.development_dispatch import DevelopmentLimits
    from app.models.development_review import PreviewDevelopmentAdmission
    from tests.test_development_agent import proposal
    from tests.test_local_development import local_configuration, planning_router

    app, actor, operator, authority, _, target, _, context = development
    stale = await fixture_coding_profile(app, target, "a" * 64)
    eligible = await fixture_coding_profile(app, target, "b" * 64, model="fixture-alternate")
    settings = local_configuration(worker_enabled=True, coding_profile_pool=(stale, eligible))
    endpoint = "http://127.0.0.1:11434"
    monkeypatch.setattr("app.development_agent.execution.resources_available", lambda _: True)
    writes = []

    def transport(request):
        if request.method == "GET" and request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {"name": "coding-model", "digest": "c" * 64},
                        {"name": "fixture-alternate", "digest": "b" * 64},
                    ]
                },
            )
        assert request.method == "POST" and request.url.path == "/api/chat"
        payload = json.loads(request.content)
        assert payload["model"] == "fixture-alternate" and "tools" not in payload
        writes.append(payload)
        return httpx.Response(
            200,
            json={
                "model": "fixture-alternate",
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 200,
                "message": {"role": "assistant", "content": proposal(context).model_dump_json()},
            },
        )

    async with httpx.AsyncClient(
        base_url=endpoint, transport=httpx.MockTransport(transport), trust_env=False
    ) as client:
        router = build_development_router(settings, planning_router(client=client))
        monkeypatch.setattr(app.state, "development_provider_settings", settings)
        monkeypatch.setattr(app.state, "development_model_router", router)
        service = DevelopmentExecutor(app, settings, router)
        limits = DevelopmentLimits(
            provider="ollama",
            model="coding-model",
            local_endpoint=endpoint,
            completion_criteria=("The accessor returns the configured value.",),
            queued_for_worker=True,
        )
        preview = await app.state.development_review_service.preview_qualified(
            actor,
            context.workspace_id,
            PreviewDevelopmentAdmission(
                authority=authority, selection=context.selection, limits=limits
            ),
        )
        assert preview.limits.coding_profile_sha256 == eligible
        assert preview.limits.model == "fixture-alternate"
        assert not writes
        service.dispatches.admit(
            operator,
            actor,
            context.workspace_id,
            authority,
            context.selection,
            preview.limits,
            preview.plan_hash,
        )
        settings.coding_profile_pool = (stale,)
        assert await service.run_once(authority.worker_id, actor) is None
        assert await service.run_once(authority.worker_id, actor) is None
        assert not writes
        with service.dispatches.repository.sessions() as session:
            assert (
                session.scalar(
                    select(DevelopmentDispatchRow).where(
                        DevelopmentDispatchRow.task_id == context.task_id
                    )
                )
                is None
            )
            deferrals = session.scalars(
                select(AuditEventRow).where(
                    AuditEventRow.task_id == context.task_id,
                    AuditEventRow.event_type == "development.admission.route_deferred",
                )
            ).all()
            assert len(deferrals) == 1
            assert deferrals[0].payload["payload"] == {
                "planHash": preview.plan_hash,
                "code": "DEVELOPMENT_PROVIDER_CHANGED",
            }
        settings.coding_profile_pool = (stale, eligible)
        result = await service.run_once(authority.worker_id, actor)
        assert result.state == "awaiting_source_approval"
        assert len(writes) == 1


def test_completed_policy_commit_keeps_draft_handoff_available_after_expiry(monkeypatch):
    from types import SimpleNamespace

    from app.development_agent import native_queue
    from app.operating_native_commit import COMMIT_DECISION
    from app.operational_authorization import DECISION_ISSUER

    plan = SimpleNamespace(plan_hash="a" * 64)
    row = SimpleNamespace(id="workspace")
    event = SimpleNamespace(
        id="decision",
        event_type=COMMIT_DECISION,
        payload={"payload": {"plan": {}, "decision": {"approved_by": "operator"}}},
    )
    actor = SimpleNamespace(actor_id="worker")
    native = SimpleNamespace(permission=lambda *_: None)
    service = SimpleNamespace(
        app=SimpleNamespace(state=SimpleNamespace(self_build_native_commit_service=native))
    )
    queue = SimpleNamespace(
        kind="commit",
        queued_by=DECISION_ISSUER,
        supersedes_queue_id=None,
        refs=dict(
            approval_id=event.id,
            command_id="task-commit",
            worker_id="worker",
            preparation_command_id="preparation",
            inspection_approval_id="inspection",
            expected_plan_hash=plan.plan_hash,
            expected_inspection_plan_hash="b" * 64,
        ),
    )
    authority = SimpleNamespace(worker_id="worker", lease_token="fixture-lease")
    session = SimpleNamespace(get=lambda *_: event)
    current = SimpleNamespace(state="committed", original_approval_id=event.id, plan=plan)

    def expired(*_):
        raise DomainError("OPERATING_NATIVE_COMMIT_EXPIRED_OR_FOREIGN", "Fixture expired.", 403)

    journal = SimpleNamespace(
        intent=lambda *_: (object(),),
        project=lambda *_: (current, 0),
        approval=expired,
    )
    monkeypatch.setattr(native_queue, "NativeCommitJournal", lambda *_: journal)
    monkeypatch.setattr(
        native_queue, "NativeCommitPlan", SimpleNamespace(model_validate=lambda _: plan)
    )
    check = native_queue.require_queue_authority
    with pytest.raises(DomainError) as pending:
        check(service, actor, authority, queue, row, session, allow_settled_commit=True)
    assert pending.value.code == "OPERATING_NATIVE_COMMIT_EXPIRED_OR_FOREIGN"
    current.state = "checkpointed"
    check(service, actor, authority, queue, row, session, allow_settled_commit=True)
    with pytest.raises(DomainError):
        check(service, actor, authority, queue, row, session)
    current.original_approval_id = "foreign-approval"
    with pytest.raises(DomainError) as foreign:
        check(service, actor, authority, queue, row, session, allow_settled_commit=True)
    assert foreign.value.code == "DEVELOPMENT_NATIVE_SOURCE_CONFLICT"


def test_publication_queue_guard_returns_no_value_and_rechecks_after_selection(monkeypatch):
    from types import SimpleNamespace

    from app.development_agent import native_queue
    from app.github_publication.validation_consumer import require_guard

    limits = SimpleNamespace(queued_for_worker=True)
    root = SimpleNamespace(plan=SimpleNamespace(limits=limits))
    value = SimpleNamespace(workspace_id="workspace", dispatch_id="dispatch", kind="publication")
    checks = []
    service = SimpleNamespace(
        settings=SimpleNamespace(worker_enabled=True),
        dispatches=SimpleNamespace(remaining_seconds=checks.append),
    )
    monkeypatch.setattr(native_queue, "checked_dispatch", lambda *_: (root, object()))
    monkeypatch.setattr(native_queue, "selected", lambda *a, **kw: value)

    def guard():
        return native_queue.queued_guard(service, object(), object(), value)

    require_guard(guard, "GITHUB_ADDITIONAL_AUTHORITY_LOST")
    assert checks == [root, root]

    def revoke(*a, **kw):
        service.settings.worker_enabled = False
        return value

    monkeypatch.setattr(native_queue, "selected", revoke)
    with pytest.raises(DomainError) as lost:
        require_guard(guard, "GITHUB_ADDITIONAL_AUTHORITY_LOST")
    assert lost.value.code == "DEVELOPMENT_WORKER_DISABLED"


def test_completed_policy_draft_can_handoff_without_live_effect_approval(monkeypatch):
    from types import SimpleNamespace

    from app.development_agent import native_queue
    from app.github_publication import journal
    from app.operating_draft_publication import DRAFT_DECISION
    from app.operational_authorization import DECISION_ISSUER
    from tests.test_publication_lifecycle import plan

    measured = plan()
    row = SimpleNamespace(id=measured.workspace_id)
    actor = SimpleNamespace(actor_id=measured.actor_id)
    authority = SimpleNamespace(worker_id="worker", lease_token="fixture-lease")
    event = SimpleNamespace(
        id="decision",
        event_type=DRAFT_DECISION,
        payload={"payload": {"plan": measured.model_dump(mode="json")}},
    )
    queue = SimpleNamespace(
        kind="publication",
        queued_by=DECISION_ISSUER,
        supersedes_queue_id=None,
        refs=dict(
            approval_id=event.id,
            command_id="draft",
            worker_id=authority.worker_id,
            expected_plan_hash=measured.plan_hash,
        ),
    )
    snapshot = None
    retained = []

    def expired(*_):
        raise DomainError("OPERATING_DRAFT_DECISION_INVALID", "Fixture expired.", 403)

    configured = SimpleNamespace(live=expired, permission=lambda *_: None)
    service = SimpleNamespace(
        app=SimpleNamespace(
            state=SimpleNamespace(
                github_publication_service=configured, self_build_native_commit_service=object()
            )
        )
    )
    session = SimpleNamespace(get=lambda *_: event)
    monkeypatch.setattr(
        journal,
        "PublicationJournal",
        lambda _: SimpleNamespace(acknowledged_draft=lambda *_: snapshot),
    )
    monkeypatch.setattr(
        native_queue, "require_retained_provenance", lambda *args: retained.append(args)
    )
    check = native_queue.require_queue_authority
    with pytest.raises(DomainError) as pending:
        check(service, actor, authority, queue, row, session, allow_settled_publication=True)
    assert pending.value.code == "OPERATING_DRAFT_DECISION_INVALID"
    snapshot = object()
    check(service, actor, authority, queue, row, session, allow_settled_publication=True)
    assert len(retained) == 1 and retained[0][2] is event
    with pytest.raises(DomainError):
        check(service, actor, authority, queue, row, session)


def _check_supervised_queue(app, actor, operator, queued, approval, authority, monkeypatch):
    """Reopen the actual operator queue without a standing signer or a worker router."""
    from contextlib import nullcontext
    from pathlib import Path
    from types import SimpleNamespace

    from app.models.validation_journal import JournalRequest
    from app.validation_journal import maintenance_entry as entry
    from app.validation_journal.worker_verification import worker_database

    settings = app.state.settings
    scope = entry.SupervisedValidation(
        task_id=queued.task_id,
        workspace_id=queued.workspace_id,
        source_actor_id=actor.actor_id,
        operator_sid="S-1-5-21-1-2-3-1001",
        queue_id=queued.queue_id,
        validation_approval_id=approval.approval_id,
        execution_plan_hash=approval.plan.execution_plan_hash,
        release="release-" + "a" * 40,
        guest_profile_sha256="b" * 64,
        template_sha256="c" * 64,
        template_layout_sha256="b" * 64,
        collector_key_sha256="f" * 64,
        enrollment_sha256="d" * 64,
        start_script_sha256="e" * 64,
        command_key_id="command",
        observation_key_id="observation",
    )
    profile = entry.ProtectedRuntimeProfile(
        database=worker_database(app),
        database_owner=scope.operator_sid,
        operator_id=operator.actor_id,
        repositories=json.loads(settings.self_build_repositories_json),
        git_executable=Path(settings.self_build_git_executable),
        git_sha256=settings.self_build_git_sha256,
        collector_id="fixture",
        receipt_key_id="key-1",
        supervised=scope,
    )
    request = JournalRequest(
        worker_id=authority.worker_id,
        lease_token=authority.lease_token,
        approval_id=scope.validation_approval_id,
        expected_plan_hash=scope.execution_plan_hash,
    )
    with monkeypatch.context() as fixture:
        # Exercise application composition with temporary custody and collector fixtures only.
        fixture.setattr(entry, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=True)))
        fixture.setattr(entry, "os", SimpleNamespace(name="nt", O_RDONLY=entry.os.O_RDONLY))
        fixture.setattr(entry, "windows_directory", lambda *a, **kw: nullcontext(1))
        fixture.setattr(entry, "private_windows_acl", lambda *a: None)
        fixture.setattr(entry, "private_acl", lambda *a: None)
        fixture.setattr(entry, "collector_provider", lambda _: lambda: b"k" * 32)
        fixture.setattr(
            "app.validation_journal.supervised._elevated_owner", lambda: scope.operator_sid
        )

        def current():
            return None

        with entry._open_protected_journal(profile, authority_check=current) as journal:
            state = journal.app.state
            assert state.engine is not app.state.engine and state.development_model_router is None
            assert (
                state.protected_maintenance_only
                and not state.autonomous_worker_service.settings.autonomous_worker_enabled
            )
            with journal.repository.sessions() as session:
                _, _, plan = journal._fence(
                    actor, queued.workspace_id, request, session, advancing=True
                )
                assert plan == approval.plan
                for changed in (
                    scope.model_copy(update={"queue_id": "0" * 64}),
                    scope.model_copy(update={"validation_approval_id": "wrong"}),
                    scope.model_copy(update={"purpose": "review"}),
                    scope.model_copy(update={"task_id": "wrong"}),
                ):
                    state.supervised_validation = (changed, current)
                    with pytest.raises(DomainError):
                        journal._fence(actor, queued.workspace_id, request, session)
                state.supervised_validation = (scope, lambda: None)
                with pytest.raises(DomainError):
                    journal._fence(actor, queued.workspace_id, request, session)

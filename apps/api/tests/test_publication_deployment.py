"""Trusted profile replacement revokes captured consumers without granting evidence."""

import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from app.core.errors import DomainError
from app.github_publication.capacity import PublicationSlots
from app.github_publication.deployment import configure, configure_observation, observation_profile
from app.github_publication.observation_profile import GitHubObservationProfileSettings
from app.main import create_app
from app.repositories.process_slots import CapacityUnavailable
from app.self_build.commit_runner import require_validation
from tests.test_github_git_protocol import TARGET


def profile(app, **options):
    return configure(app, target=TARGET, publisher_ids=(42,), **options)


class FixtureConsumer:
    # Interface-only fixture; no protected B receipt or source effect is created.
    def __init__(self):
        self.calls = 0

    def require_commit(self, *args):
        self.calls += 1


def observation_settings(**changes):
    return (
        dict(
            repository_id=1,
            owner="example",
            name="repository",
            base_branch="main",
            branch_prefix="codex/",
            publisher_ids=[42],
            credential_target="Jarvis/GitHub/observation",
        )
        | changes
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"repository_id": True},
        {"owner": "https://github.com/example"},
        {"base_branch": "codex/main"},
        {"branch_prefix": "refs/heads/"},
        {"publisher_ids": [42, 42]},
        {"publisher_ids": [False]},
        {"credential_target": "Other/Application/secret"},
        {"credential_target": "Jarvis/GitHub/"},
        {"credential_target": "Jarvis/GitHub/../../etc"},
        {"credential_value": "fixture-must-not-appear"},
    ],
)
def test_observation_profile_rejects_unscoped_configuration(changes):
    with pytest.raises(ValidationError) as error:
        GitHubObservationProfileSettings.model_validate(observation_settings(**changes))
    assert "fixture-must-not-appear" not in str(error.value)


def test_observation_profile_defaults_off_and_requires_an_operator():
    assert (
        Settings(
            _env_file=None, JARVIS_GITHUB_OBSERVATION_PROFILE_JSON=""
        ).github_observation_profile
        is None
    )
    with pytest.raises(ValidationError, match="configured independent operator"):
        Settings(
            _env_file=None,
            JARVIS_REMOTE_CONTROL_ENABLED=False,
            JARVIS_GITHUB_OBSERVATION_PROFILE_JSON=json.dumps(observation_settings()),
        )
    unconfigured = NS(state=NS())
    with pytest.raises(DomainError) as error:
        configure_observation(
            unconfigured, GitHubObservationProfileSettings.model_validate(observation_settings())
        )
    assert error.value.code == "GITHUB_OBSERVATION_OPERATOR_UNCONFIGURED"
    assert observation_profile(unconfigured) is None


def test_replaced_observer_profile_or_operator_is_refused_before_io():
    remote = NS(access=object())
    app = NS(state=NS(remote_control_service=remote, self_build_native_commit_service=object()))
    active = profile(app)
    read_settings = GitHubObservationProfileSettings.model_validate(observation_settings())
    first = configure_observation(app, read_settings)
    assert first is observation_profile(app)
    assert app.state.github_publication_service is active
    first.configuration_guard()
    second = configure_observation(app, read_settings)
    assert second is observation_profile(app)
    with pytest.raises(DomainError) as error:
        first.configuration_guard()
    assert error.value.code == "NATIVE_PUBLICATION_OBSERVATION_PROFILE_CHANGED"
    app.state.remote_control_service = NS(access=object())
    with pytest.raises(DomainError) as error:
        second.configuration_guard()
    assert error.value.code == "NATIVE_PUBLICATION_OBSERVATION_PROFILE_CHANGED"


def test_stock_observer_startup_only_exposes_scoped_metadata(tmp_path, monkeypatch):
    from datetime import UTC, datetime, timedelta

    from fastapi.testclient import TestClient
    from pydantic import SecretStr
    from sqlalchemy import func, select

    from app.agent_runtime.authorization import RuntimeActorContext
    from app.autonomous_worker.router import actor as local_actor
    from app.db.models import AuditEventRow, OutboxEventRow
    from app.github_publication.lifecycle import fold
    from app.github_publication.windows_credential_reader import WindowsCredentialBroker
    from app.main import create_app
    from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
    from app.result_review import post_publication
    from app.runtime_supervisor.remote_listener import ListenerSurface
    from tests.test_agent_runtime_authorization import create_actor
    from tests.test_github_publication_readiness import observation
    from tests.test_publication_lifecycle import history

    database_url = "sqlite:///" + (tmp_path / "spot.db").as_posix()
    monkeypatch.setenv("JARVIS_REMOTE_CONTROL_ENABLED", "false")
    monkeypatch.setenv("JARVIS_GITHUB_OBSERVATION_PROFILE_JSON", "")
    monkeypatch.setenv("JARVIS_GITHUB_OBSERVATION_WATCH_JSON", "{}")
    seed = create_app(database_url=database_url)
    operator_id = create_actor(seed, "observer-operator")
    frozen = fold(history())
    identity = seed.state.identity_service
    scope_grants = {}
    for action in ("observe", "watch"):
        permission = identity.create_definition(
            "permission",
            CreatePermissionRequest(
                stable_key=f"self_build.github.{action}",
                display_name=f"{action} exact PR",
                resource_type="task",
                action=action,
            ),
        )
        scope_grants[action] = AssignPermissionRequest(
            permission_id=permission.id,
            effect="allow",
            resource_type="task",
            resource_id=frozen.plan.task_id,
        )
    identity.assign_permission(operator_id, scope_grants["watch"])
    seed.state.engine.dispose()

    token = "p" * 48
    origin = "https://remote.test:8443"
    monkeypatch.setenv("JARVIS_REMOTE_CONTROL_ENABLED", "true")
    monkeypatch.setenv("JARVIS_REMOTE_OPERATOR_ID", operator_id)
    monkeypatch.setenv("JARVIS_REMOTE_OPERATOR_TOKEN", token)
    monkeypatch.setenv("JARVIS_REMOTE_ORIGIN", origin)
    monkeypatch.setenv("JARVIS_GITHUB_OBSERVATION_PROFILE_JSON", json.dumps(observation_settings()))
    monkeypatch.setenv(
        "JARVIS_GITHUB_OBSERVATION_WATCH_JSON",
        json.dumps(
            {
                "enabled": True,
                "operator_id": operator_id,
                "targets": [
                    {
                        "workspace_id": frozen.plan.workspace_id,
                        "publication_id": frozen.operation_id,
                        "delivery_digest": frozen.digest,
                    }
                ],
                "expires_at": (datetime.now(UTC) + timedelta(minutes=10)).isoformat(),
            }
        ),
    )
    credential_calls = []

    def resolve(broker):
        credential_calls.append(broker)
        return SecretStr("fake-local-observer-token")

    monkeypatch.setattr(WindowsCredentialBroker, "resolve", resolve)
    app = create_app(database_url=database_url)
    read_profile = observation_profile(app)
    assert read_profile is app.state.github_observation_profile
    assert getattr(app.state, "github_publication_service", None) is None
    with pytest.raises(DomainError) as error:
        require_validation(
            getattr(app.state, "native_commit_validation_consumer", None), None, "", None
        )
    assert error.value.code == "GIT_COMMIT_VALIDATION_UNAVAILABLE"
    assert not credential_calls

    def position(session, actor, workspace_id, publication_id):
        assert actor.actor_id == operator_id
        assert (workspace_id, publication_id) == (frozen.plan.workspace_id, frozen.operation_id)
        return (NS(task_id=frozen.plan.task_id, publication=frozen),)

    def collect(configured, number, base, guard, *, expected_branch, expected_head, review_proofs):
        assert guard() is None
        assert configured is read_profile
        assert expected_branch == frozen.plan.branch and expected_head == frozen.plan.commit_sha
        configured.broker.resolve()
        return observation(pr_number=number, approved_base_sha=base, observed_at=datetime.now(UTC))

    monkeypatch.setattr(app.state.native_publication_review_service, "position", position)
    monkeypatch.setattr(post_publication, "collect_guarded", collect)
    app.dependency_overrides[local_actor] = lambda: RuntimeActorContext(
        actor_id="agent-engineer", stable_key="test-identity"
    )
    headers = {"Authorization": "Bearer " + token}
    remote = TestClient(app, base_url=origin)
    loopback = TestClient(
        ListenerSurface(app, loopback=True),
        base_url="http://127.0.0.1:8000",
        client=("127.0.0.1", 54321),
    )
    path = f"/api/remote/results/native-publications/{frozen.plan.workspace_id}/{frozen.operation_id}/observe"
    request = {"expected_delivery_digest": frozen.digest}
    assert remote.post(path, json=request).status_code == 401
    denied = remote.post(path, headers=headers, json=request)
    assert denied.status_code == 403
    assert denied.json()["error"]["code"] == "NATIVE_PUBLICATION_OBSERVATION_PERMISSION_DENIED"
    assert not credential_calls
    app.state.identity_service.assign_permission(operator_id, scope_grants["observe"])
    wrong = remote.post(path, headers=headers, json={"expected_delivery_digest": "f" * 64})
    assert wrong.json()["error"]["code"] == "NATIVE_PUBLICATION_OBSERVATION_DELIVERY_CHANGED"

    def change_counts():
        with app.state.repository.session_factory() as session:
            return tuple(
                session.scalar(select(func.count()).select_from(model))
                for model in (AuditEventRow, OutboxEventRow)
            )

    before = change_counts()
    execution = {
        "command_id": "prepare-publish",
        "expected_plan_hash": frozen.plan.plan_hash,
        "approval_id": "approval",
        "worker_id": "worker",
        "lease_token": "unused",
    }
    plan = frozen.plan.model_dump(mode="json")
    publication_path = f"/api/self-build/workspaces/{frozen.plan.workspace_id}/publication"
    for client, route, content, request_headers in (
        (
            loopback,
            publication_path + "/preview",
            {
                "native_command_id": frozen.plan.native_command_id,
                "validation_journal_id": frozen.plan.validation_journal_id,
            },
            {},
        ),
        (loopback, publication_path, {"plan": plan, "execution": execution}, {}),
        (loopback, publication_path + f"/{frozen.operation_id}/observe", execution, {}),
        (
            remote,
            "/api/remote/self-build/publications/approve",
            {"plan": plan, "expected_plan_hash": frozen.plan.plan_hash},
            headers,
        ),
    ):
        denied = client.post(route, json=content, headers=request_headers)
        assert denied.status_code == 503, denied.text
        assert denied.json()["error"]["code"] == "GITHUB_PUBLICATION_UNCONFIGURED"
    assert change_counts() == before and not credential_calls

    for changes in (
        {"repository_id": 99},
        {"owner": "other-owner"},
        {"base_branch": "alternate"},
        {"branch_prefix": "codex/other/"},
        {"publisher_ids": [99]},
    ):
        configure_observation(
            app, GitHubObservationProfileSettings.model_validate(observation_settings(**changes))
        )
        denied = remote.post(path, headers=headers, json=request)
        assert denied.status_code in (403, 409), denied.text
    assert not credential_calls
    read_profile = configure_observation(
        app, GitHubObservationProfileSettings.model_validate(observation_settings())
    )
    assert getattr(app.state, "development_publication_source_reader", None) is None
    observed = remote.post(path, headers=headers, json=request)
    assert observed.status_code == 200, observed.text
    assert observed.json()["data"]["execution_authorized"] is False
    (receipt,) = app.state.native_publication_watcher.tick()
    assert receipt.delivered_commit_sha == frozen.plan.commit_sha
    assert credential_calls == [read_profile.broker, read_profile.broker]
    assert change_counts() == before
    remote.close()
    loopback.close()
    app.state.engine.dispose()


def test_replacement_clears_omitted_native_consumer_and_revokes_captured_profile():
    app = NS(state=NS(self_build_native_commit_service=object()))
    delegate = FixtureConsumer()
    original = profile(app, native_commit_validation_consumer=delegate)
    captured = app.state.native_commit_validation_consumer
    original.configuration_guard()
    replacement = profile(app)
    assert replacement is app.state.github_publication_service
    assert replacement.slots is original.slots
    assert app.state.native_commit_validation_consumer is None
    with pytest.raises(DomainError) as error:
        captured.require_commit(object(), "workspace", object())
    assert error.value.code == "GIT_COMMIT_VALIDATION_PROFILE_CHANGED"
    assert delegate.calls == 0
    with pytest.raises(DomainError) as error:
        original.configuration_guard()
    assert error.value.code == "GITHUB_PUBLICATION_PROFILE_CHANGED"
    with pytest.raises(DomainError) as error:
        original.live(object(), object(), object(), None)
    assert error.value.code == "GITHUB_PUBLICATION_PROFILE_CHANGED"
    replacement.configuration_guard()


def test_publication_scope_stays_owned_by_a_live_process_after_expiry(tmp_path):
    from app.db.session import create_database_engine, create_session_factory
    from tests.test_persistence import database_url

    url = database_url(tmp_path / "publication-capacity.db")
    app = create_app(database_url=url)
    engine = create_database_engine(url)
    now = [datetime.now(UTC)]
    first = PublicationSlots(
        app.state.self_build_native_commit_service.repository.sessions,
        maximum=2,
        clock=lambda: now[0],
    )
    restarted = PublicationSlots(create_session_factory(engine), maximum=2, clock=lambda: now[0])
    try:
        with first.hold("a" * 64):
            now[0] += timedelta(seconds=60)
            with pytest.raises(DomainError) as busy, restarted.hold("a" * 64):
                pytest.fail("the active branch scope was reused")
            assert busy.value.code == "GITHUB_PUBLICATION_CAPACITY_BUSY"
            with restarted.hold("b" * 64):
                assert first.occupied(now[0]) == 2
                with pytest.raises(DomainError) as at_limit, first.hold("c" * 64):
                    pytest.fail("the total stage limit was exceeded")
                assert at_limit.value.code == "GITHUB_PUBLICATION_CAPACITY_BUSY"
        with restarted.hold("a" * 64):
            assert first.occupied(now[0]) == 1
    finally:
        engine.dispose()
        app.state.engine.dispose()


def test_system_status_measures_guarded_publication_slots_without_reading_a_credential(tmp_path):
    from fastapi.testclient import TestClient

    from tests.test_persistence import database_url

    app = create_app(database_url=database_url(tmp_path / "publication-status.db"))
    with TestClient(app) as client:

        def status():
            response = client.get("/api/system/status")
            assert response.status_code == 200
            return response.json()["data"]

        assert status()["githubPublicationCapacity"]["occupiedSlots"] is None
        service = configure(
            app,
            target=TARGET,
            publisher_ids=(12,),
            credential_target="Jarvis/GitHub/status-fixture",
            validation_service=object(),
            verified_boundary_guard=lambda: pytest.fail("Status reached validation"),
            hosted_ci_guard=lambda: pytest.fail("Status tried to authorize hosted CI"),
        )
        assert status()["githubPublicationCapacity"]["occupiedSlots"] == 0
        with service.slots.hold("a" * 64):
            system = status()
        assert system["githubPublicationCapacity"]["status"] == "waiting"
        assert system["githubPublicationCapacity"]["occupiedSlots"] == 1
        assert system["githubObservationCapacity"]["occupiedSlots"] is None


def test_publication_retries_cleanup_without_guessing_whether_io_settled(tmp_path, monkeypatch):
    from tests.test_persistence import database_url

    app = create_app(database_url=database_url(tmp_path / "publication-cleanup.db"))
    slots = profile(app).slots
    release = slots.release_settled

    def unavailable(claim):
        raise CapacityUnavailable

    try:
        with monkeypatch.context() as patch:
            patch.setattr(slots, "release_settled", unavailable)
            with slots.hold("a" * 64):
                assert slots.occupied(slots.clock()) == 1
            assert slots.occupied(slots.clock()) == 1
        replacement = profile(app).slots
        assert replacement is slots
        assert slots.release_settled == release
        with replacement.hold("a" * 64):
            assert slots.occupied(slots.clock()) == 1
        assert slots.occupied(slots.clock()) == 0
    finally:
        app.state.engine.dispose()


def test_capacity_admission_precedes_publication_intent_and_preserves_durable_replay(
    tmp_path, monkeypatch
):
    from app.github_publication import orchestrator
    from app.self_build import commit_recovery_read
    from tests.test_persistence import database_url

    app = create_app(database_url=database_url(tmp_path / "publication-admission.db"))
    service = profile(app)
    plan = NS(
        task_id="fixture-task",
        workspace_id="fixture-workspace",
        native_command_id="fixture-native",
        native_plan_hash="native-plan",
        source_snapshot_digest="source",
        repository_id=123,
        branch="codex/fixture",
        commit_sha="commit",
    )
    request = NS(command_id="fixture-publication")
    fixture_ack = NS(state="pr_created", pr_number=7, plan=plan)
    current = None
    checked_effects = []
    acknowledgements = []

    class Journal:
        def read(self, *args):
            if current is None:
                raise DomainError("GITHUB_PUBLICATION_NOT_FOUND", "Fixture reply.", 404)
            return current

        def append(self, *args, **kwargs):
            pytest.fail("capacity busy or historical replay wrote publication intent")

        def acknowledge(self, actor, request, snapshot, source_guard):
            acknowledgements.append(snapshot)
            return snapshot

        def checkpoint(self, *args):
            return (True,)

    def inspect(*args, finalize, **kwargs):
        history = NS(
            current=NS(
                state="checkpointed", plan=NS(plan_hash="native-plan", snapshot_digest="source")
            )
        )
        return finalize(None, history, NS(commit_sha="commit"), lambda: None)

    def forbidden(*args, **kwargs):
        pytest.fail("capacity busy or historical replay reached a transport or charged an attempt")

    def advance():
        return orchestrator.advance_publication(
            service, object(), request, plan, before_effect=forbidden
        )

    monkeypatch.setattr(service, "live", lambda *args: None)
    monkeypatch.setattr(service, "require_effect", lambda *args: checked_effects.append(True))
    monkeypatch.setattr(orchestrator, "PublicationJournal", lambda _: Journal())
    monkeypatch.setattr(commit_recovery_read, "inspect_recovery", inspect)
    monkeypatch.setattr(orchestrator, "GitHubPublisherAPI", forbidden)
    monkeypatch.setattr(orchestrator, "GitHubPushHTTPS", forbidden)
    try:
        with service.slots.hold("a" * 64):
            with pytest.raises(DomainError) as busy:
                advance()
            assert busy.value.code == "GITHUB_PUBLICATION_CAPACITY_BUSY"
            assert not checked_effects and not acknowledgements
            current = fixture_ack
            assert advance() is fixture_ack
            assert checked_effects == [True] and acknowledgements == [fixture_ack]
    finally:
        app.state.engine.dispose()


def test_profile_replacement_during_validation_refuses_the_result():
    app = NS(state=NS(self_build_native_commit_service=object()))

    class Reconfigured:
        def require_commit(self, *args):
            profile(app)

    profile(app, native_commit_validation_consumer=Reconfigured())
    captured = app.state.native_commit_validation_consumer
    with pytest.raises(DomainError) as error:
        captured.require_commit(object(), "workspace", object())
    assert error.value.code == "GIT_COMMIT_VALIDATION_PROFILE_CHANGED"


@pytest.mark.parametrize("boundary", ["validation", "hosted_ci"])
def test_publication_profile_replacement_in_effect_guard_refuses_return(monkeypatch, boundary):
    app = NS(state=NS(self_build_native_commit_service=object()))

    def callback(name):
        if boundary == name:
            profile(app)

    original = profile(app, hosted_ci_guard=lambda: callback("hosted_ci"))
    original.native = NS(repository=NS(sessions=lambda: nullcontext(None)))
    original.validation = NS(require=lambda *args: callback("validation"))
    original.broker = object()  # Interface-only fixture; never resolves a credential.
    monkeypatch.setattr(original, "live", lambda *args: original.configuration_guard())
    with pytest.raises(DomainError) as error:
        original.require_effect(object(), object(), object())
    assert error.value.code == "GITHUB_PUBLICATION_PROFILE_CHANGED"
    assert app.state.github_publication_service is not original


def test_invalid_replacement_preserves_existing_profile_atomically():
    app = NS(state=NS(self_build_native_commit_service=object()))
    original = profile(app, native_commit_validation_consumer=FixtureConsumer())
    captured = app.state.native_commit_validation_consumer
    with pytest.raises(DomainError):
        profile(app, native_commit_validation_consumer=True)
    assert app.state.github_publication_service is original
    assert app.state.native_commit_validation_consumer is captured


def test_profile_revocation_closes_unaccepted_coroutine():
    app = NS(state=NS(self_build_native_commit_service=object()))
    returned = []

    async def unexecuted():
        pytest.fail("unaccepted callback must not execute")

    class Reconfigured:
        def require_commit(self, *args):
            value = unexecuted()
            returned.append(value)
            profile(app)
            return value

    profile(app, native_commit_validation_consumer=Reconfigured())
    captured = app.state.native_commit_validation_consumer
    with pytest.raises(DomainError):
        captured.require_commit(object(), "workspace", object())
    assert returned[0].cr_frame is None


def test_wrapped_boolean_or_async_consumer_still_cannot_grant_native_effects():
    app = NS(state=NS(self_build_native_commit_service=object()))

    class BooleanConsumer:
        def require_commit(self, *args):
            return True

    class AsyncConsumer:
        async def require_commit(self, *args):
            pytest.fail("asynchronous consumer must not execute")

    for delegate in (BooleanConsumer(), AsyncConsumer()):
        profile(app, native_commit_validation_consumer=delegate)
        with pytest.raises(DomainError) as error:
            require_validation(
                app.state.native_commit_validation_consumer, object(), "workspace", object()
            )
        assert error.value.code == "GIT_COMMIT_VALIDATION_UNAVAILABLE"


def test_configured_consumer_forwards_scoped_factory_and_preserves_plain_fallback():
    app = NS(state=NS(self_build_native_commit_service=object()))
    args, calls = (object(), "workspace", object()), []

    class Scoped(FixtureConsumer):
        def execution_gate(self, *values):
            assert values == args
            calls.append("factory")
            return NS(require_commit=lambda *values: calls.append(("scoped", values)))

        def require_commit(self, *values):
            pytest.fail("Scoped factory must survive upfront publication composition")

    profile(app, native_commit_validation_consumer=Scoped())
    captured = app.state.native_commit_validation_consumer
    gate = captured.execution_gate(*args)
    require_validation(gate, *args)
    require_validation(gate, *args)
    assert calls == ["factory", ("scoped", args), ("scoped", args)]
    plain = FixtureConsumer()
    profile(app, native_commit_validation_consumer=plain)
    captured = app.state.native_commit_validation_consumer
    assert captured.execution_gate(*args) is captured
    require_validation(captured, *args)
    require_validation(captured, *args)
    assert plain.calls == 2


@pytest.mark.parametrize(
    "boundary", ["before_factory", "during_factory", "before_gate", "during_gate"]
)
def test_scoped_factory_and_every_gate_call_recheck_current_profile(boundary):
    app = NS(state=NS(self_build_native_commit_service=object()))
    calls = []

    class Scoped(FixtureConsumer):
        def execution_gate(self, *args):
            calls.append("factory")
            if boundary == "during_factory":
                profile(app)

            def check(*args):
                calls.append("gate")
                if boundary == "during_gate":
                    profile(app)

            return NS(require_commit=check)

    profile(app, native_commit_validation_consumer=Scoped())
    captured = app.state.native_commit_validation_consumer
    args = object(), "workspace", object()
    if boundary == "before_factory":
        profile(app)
    if boundary in {"before_factory", "during_factory"}:
        with pytest.raises(DomainError) as error:
            captured.execution_gate(*args)
        assert error.value.code == "GIT_COMMIT_VALIDATION_PROFILE_CHANGED"
        assert calls == ([] if boundary == "before_factory" else ["factory"])
    else:
        gate = captured.execution_gate(*args)
        if boundary == "before_gate":
            require_validation(gate, *args)
            profile(app)
        with pytest.raises(DomainError) as error:
            require_validation(gate, *args)
        assert error.value.code == "GIT_COMMIT_VALIDATION_PROFILE_CHANGED"
        assert calls.count("gate") == 1


@pytest.mark.parametrize("returned", [True, None, "async"])
def test_scoped_factory_cannot_return_an_unaccepted_gate(returned):
    app = NS(state=NS(self_build_native_commit_service=object()))
    values = []

    async def unused():
        pytest.fail("Async factory result must not execute")

    class Scoped(FixtureConsumer):
        def execution_gate(self, *args):
            value = unused() if returned == "async" else returned
            values.append(value)
            return value

    profile(app, native_commit_validation_consumer=Scoped())
    with pytest.raises(DomainError) as error:
        app.state.native_commit_validation_consumer.execution_gate(object(), "workspace", object())
    assert error.value.code == "GIT_COMMIT_VALIDATION_UNAVAILABLE"
    if returned == "async":
        assert values[0].cr_frame is None

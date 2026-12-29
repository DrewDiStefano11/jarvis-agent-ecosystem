"""Host discovery uses real isolated audit/outbox storage. No network or service effects."""

from types import SimpleNamespace

import pytest

from app import routine_host as host
from app.core.errors import DomainError
from app.main import create_app
from tests.test_task_leases import database_url


@pytest.fixture
def runtime(tmp_path):
    app = create_app(database_url=database_url(tmp_path / "host.db"))
    try:
        yield app.state.operating_authorization
    finally:
        app.state.engine.dispose()


def emit(auth, session, kind, actor, **payload):
    return auth.emit(session, kind, "task-demo", actor, payload)


def decision(auth, session, policy):
    return emit(
        auth,
        session,
        host.DRAFT_DECISION,
        host.DECISION_ISSUER,
        policy_id=policy,
        plan={"workspace_id": "workspace"},
        decision={"command_id": "cmd"},
    )


def receipt(auth, session, approval, command="cmd"):
    emit(
        auth,
        session,
        host.EVENT,
        "author",
        entry={"kind": "pr_created"},
        commandId=command,
        approvalId=approval,
        operationId="publication",
    )


def test_only_current_policy_drafts_with_a_matching_creation_event(runtime):
    auth = runtime
    with auth.leases._write() as session:
        current = auth.system(session).event_session_id
        first = decision(auth, session, "one")
        receipt(auth, session, first, "wrong")
        assert host._drafts(session, current) == []
        receipt(auth, session, first)
        assert host._drafts(session, "foreign") == []
        assert host._drafts(session, current) == [("one", "workspace", "publication")]
        receipt(auth, session, decision(auth, session, "two"))
        emit(auth, session, host.POLICY_REVOKED, "operator", policy_id="one")
        assert host._drafts(session, current) == [("two", "workspace", "publication")]
        emit(auth, session, host.MERGED, host.ISSUER, policy_id="two")
        assert host._drafts(session, current) == []


def test_release_selection_requires_a_unique_matching_handoff(runtime):
    auth = runtime
    with auth.leases._write() as session:
        current = auth.system(session).event_session_id
        active = SimpleNamespace(policy_id="one")
        data = dict(policy_id="one", workspace_id="w", operation_id="o")
        emit(auth, session, host.MERGED, "author", **data)
        assert host._release(session, current, None) is None
        with pytest.raises(DomainError):
            host._release(session, current, active)
        emit(auth, session, host.MERGED, host.ISSUER, **data)
        emit(auth, session, host.OPENED, host.DEPLOYER, status="deferred", policy_id="one")
        assert host._release(session, current, None) == host.DraftReference("one", "w", "o")
        emit(auth, session, host.MERGED, host.ISSUER, **{**data, "policy_id": "two"})
        with pytest.raises(DomainError):
            host._release(session, current, None)
        assert host._release(session, current, active).policy_id == "one"
        emit(auth, session, host.OPENED, host.DEPLOYER, status="deployed", policy_id="one")
        assert host._release(session, current, None).policy_id == "two"
        emit(auth, session, host.OPENED, host.DEPLOYER, status="rolled_back", policy_id="two")
        assert host._release(session, current, None) is None


def test_revoked_release_cannot_block_an_eligible_successor(runtime):
    with runtime.leases._write() as session:
        current = runtime.system(session).event_session_id
        for policy in ("revoked", "next"):
            emit(
                runtime,
                session,
                host.MERGED,
                host.ISSUER,
                policy_id=policy,
                workspace_id="w",
                operation_id="o",
            )
        emit(runtime, session, host.POLICY_REVOKED, "operator", policy_id="revoked")
        assert host._release(session, current, None).policy_id == "next"


def test_rejects_worker_and_publisher_contexts(runtime):
    app = runtime.app
    with pytest.raises(DomainError):
        host.integrate_once(app, None, installation_guard=None)
    with pytest.raises(DomainError):
        host.integrate_once(app, None, installation_guard=lambda: None)
    app.state.github_publication_service = SimpleNamespace(
        native=SimpleNamespace(app=app), broker=object()
    )
    with pytest.raises(DomainError):
        host.rollout_once(
            app, None, None, None, installation_guard=lambda: None, settlement_guard=lambda: None
        )


def test_deferred_draft_does_not_block_another_and_only_one_advances(runtime, monkeypatch):
    with runtime.leases._write() as session:
        for policy in ("oldest", "available", "waiting"):
            receipt(runtime, session, decision(runtime, session, policy))

    def due(session, ref, approval):
        if ref.policy_id == "waiting":
            raise DomainError("ROUTINE_DEFERRED", "later", 409)

    seen = []
    installed = SimpleNamespace(
        auth=runtime,
        leases=runtime.leases,
        authorized=lambda session, ref: ref,
        _due=due,
        advance=seen.append,
    )
    monkeypatch.setattr(host, "_installed", lambda *args: installed)
    host.integrate_once(runtime.app, None, installation_guard=None)
    assert seen == [host.DraftReference("available", "workspace", "publication")]


def test_pinned_host_composition_and_replaced_profile(runtime, tmp_path, monkeypatch):
    from app.github_publication.deployment import configure
    from app.operating_integration import integration_fingerprint
    from tests.test_routine_integration import Provider

    app = runtime.app
    repo = Provider(tmp_path)

    def configure_profile():
        return configure(
            app,
            target=repo.target,
            publisher_ids=repo.scope.publisher_ids,
            verified_boundary_guard=lambda: None,
        )

    service = configure_profile()
    standing = SimpleNamespace(
        integration_scope_sha256=integration_fingerprint(repo.scope, repo.target),
        source_validation=SimpleNamespace(allowed_paths=repo.scope.allowed_paths),
        draft_publication=SimpleNamespace(
            repository_id=repo.target.repository_id,
            publisher_policy_sha256=service.policy_digest,
        ),
        deployment_scope_sha256=host.digest({"owner": "enrolled"}),
    )
    monkeypatch.setattr(runtime, "trust", lambda: SimpleNamespace(standing=standing))
    controller = host._installed(app, repo.scope, lambda: None)
    controller.guard()
    assert host.integrate_once(app, repo.scope, installation_guard=lambda: None) is None
    pins = SimpleNamespace(model_dump=lambda **kwargs: {"owner": "enrolled"})
    assert (
        host.rollout_once(
            app,
            repo.scope,
            None,
            pins,
            installation_guard=lambda: None,
            settlement_guard=lambda: None,
        )
        is None
    )
    with runtime.leases._write() as session:
        emit(
            runtime,
            session,
            host.MERGED,
            host.ISSUER,
            policy_id="one",
            workspace_id="w",
            operation_id="op",
        )
    passed = []

    def rollout(integration, config, observed, ref, *, settlement_guard, status_client):
        assert status_client is None
        assert integration.service is service and observed is pins
        return SimpleNamespace(advance=lambda: passed.append(ref))

    monkeypatch.setattr(host, "WindowsRollout", rollout)
    host.rollout_once(
        app, repo.scope, None, pins, installation_guard=lambda: None, settlement_guard=lambda: None
    )
    assert passed == [host.DraftReference("one", "w", "op")]
    standing.deployment_scope_sha256 = "0" * 64
    with pytest.raises(DomainError):
        host.rollout_once(
            app,
            repo.scope,
            None,
            pins,
            installation_guard=lambda: None,
            settlement_guard=lambda: None,
        )
    configure_profile()
    with pytest.raises(DomainError):
        controller.guard()
    with runtime.leases._write() as session:
        runtime.system(session).emergency_stop = True
    with pytest.raises(DomainError):
        host.integrate_once(app, repo.scope, installation_guard=lambda: None)


pytest_plugins = ["tests.test_development_agent", "tests.test_development_provider"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("mock_transport_execution")
async def test_actual_paused_handoff_without_recreating_lease(development, monkeypatch):
    from app.db.models import TaskLeaseRow, TaskRow
    from app.github_publication.journal import PublicationJournal
    from tests.test_development_execution import prepare_native_pr_handoff_boundary

    await prepare_native_pr_handoff_boundary(development, monkeypatch)
    app, owner, _, _, _, _, _, context = development
    native = app.state.self_build_native_commit_service
    journal = PublicationJournal(SimpleNamespace(native=native))
    with native.repository.sessions() as session:
        row = native.repository.lookup(session, context.workspace_id)
        task = session.get(TaskRow, row.task_id)
        assert session.get(TaskLeaseRow, row.task_id) is None
        snapshot = journal.read(owner, row.id, task.result.removeprefix("publication:"))
        queued = host.ProtectedIntegration._handoff(
            SimpleNamespace(app=app),
            session,
            owner,
            row,
            snapshot,
        )
        assert queued.kind == "publication"
        assert queued.attempt_id == snapshot.plan.attempt_id
        assert session.get(TaskLeaseRow, row.task_id) is None
        with pytest.raises(DomainError):
            host.ProtectedIntegration._handoff(
                SimpleNamespace(app=app),
                session,
                owner,
                row,
                snapshot.model_copy(update={"pr_number": snapshot.pr_number + 1}),
            )
        task.status = "in_progress"
        with pytest.raises(DomainError):
            host.ProtectedIntegration._handoff(
                SimpleNamespace(app=app), session, owner, row, snapshot
            )
        session.rollback()


def test_enrolled_worker_composes_both_consumers_and_checks_scope(runtime, monkeypatch):
    from dataclasses import replace

    from app.autonomous_worker.__main__ import InstalledWorker, _install_worker
    from app.development_validation.evidence import ReceiptVerifier
    from app.github_publication.service import PublicationService
    from app.github_publication.transport import RepositoryTarget

    app = runtime.app
    target = RepositoryTarget(7, "org", "repo", "main", "codex/")
    policy = PublicationService(
        app.state.self_build_native_commit_service,
        target=target,
        publisher_ids=(42,),
        validation=None,
    ).policy_digest
    draft = SimpleNamespace(
        repository_id=7,
        base_branch="main",
        branch_prefix="codex/jarvis-",
        publisher_policy_sha256=policy,
    )
    trust = SimpleNamespace(standing=SimpleNamespace(draft_publication=draft))
    monkeypatch.setattr(runtime, "trust", lambda: trust)
    monkeypatch.setattr(
        app.state,
        "settings",
        SimpleNamespace(
            operating_verifier_trust_json="isolated", autonomous_worker_max_concurrency=1
        ),
    )
    checks = []
    profile = InstalledWorker(
        SimpleNamespace(verify=lambda receipt: pytest.fail("unexpected receipt")),
        lambda: checks.append("guard"),
        target,
        (42,),
        lambda: pytest.fail("unexpected CI"),
    )
    for invalid in (
        None,
        replace(profile, receipt_verifier=ReceiptVerifier({})),
        replace(profile, verified_boundary_guard=lambda: True),
        replace(profile, target=replace(target, repository_id=8)),
        replace(profile, hosted_ci_guard=None),
        replace(profile, publisher_ids=(43,)),
    ):
        with pytest.raises(DomainError):
            _install_worker(app, invalid)
    _install_worker(app, profile)
    journal = app.state.development_validation_journal_service
    service = app.state.github_publication_service
    native = app.state.native_commit_validation_consumer
    assert service.validation.service is journal is native.delegate.journal
    assert service is native.publication and service.broker is not None
    assert journal.verifier is profile.receipt_verifier and checks
    monkeypatch.setattr(runtime, "trust", lambda: SimpleNamespace(standing=None))
    for guard in (
        app.state.standing_worker_guard,
        service.validation.boundary_guard,
        native.delegate.boundary_guard,
    ):
        with pytest.raises(DomainError):
            guard()

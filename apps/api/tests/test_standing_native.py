"""Isolated Windows native checkout under a policy issued from a real scheduled review."""

import asyncio
import os
import subprocess
from hashlib import sha256
from pathlib import Path

import pytest
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow
from app.models.identity import AssignPermissionRequest, CreatePermissionRequest
from app.models.operational_authorization import RevokeOperatingPolicy, UseRuntimeGrant
from app.operating_development import OperatingDevelopment
from app.operational_authorization import DECISION_ISSUER
from tests import test_improvement_schedule
from tests.native_git import native_git_executable
from tests.test_development_execution import fixture_coding_profile
from tests.test_operational_authorization import candidate as candidate
from tests.test_operational_authorization import workspace as workspace
from tests.test_standing_authorization import DOC, configure, reserve, start
from tests.test_standing_authorization import live_deadline as live_deadline

pytestmark = [
    pytest.mark.skipif(os.name != "nt", reason="native materialization requires Windows"),
]


@pytest.fixture(autouse=True)
def scheduled_repo(tmp_path, monkeypatch):
    root = tmp_path / "repository"
    exe = str(native_git_executable())

    def git(*args):
        return subprocess.run(
            [exe, *args], cwd=root, check=True, capture_output=True, text=True
        ).stdout.strip()

    original = test_improvement_schedule.scheduler_fixture

    def scheduler(app, actor):
        git("init", "--initial-branch=main")
        git("config", "user.name", "Isolated fixture")
        git("config", "user.email", "fixture@example.invalid")
        git("config", "commit.gpgsign", "false")
        (root / DOC).parent.mkdir(parents=True)
        (root / DOC).write_bytes(b"Original description\n")
        git("add", DOC)
        git("commit", "-m", "isolated base")
        head = git("rev-parse", "HEAD")
        git("remote", "add", "origin", "https://github.com/example/jarvis.git")
        git("update-ref", "refs/remotes/origin/main", head)
        app.state.settings.self_build_git_executable = exe
        app.state.settings.self_build_git_sha256 = sha256(Path(exe).read_bytes()).hexdigest()
        _, _, service, policy, calls, scope = original(app, actor)
        service.policy = policy.model_copy(update={"repo_sha": head})
        return app, actor, service, service.policy, calls, scope

    monkeypatch.setattr(test_improvement_schedule, "scheduler_fixture", scheduler)
    return git


def permission(c, key, action):
    identity = c.app.state.identity_service
    grant = identity.create_definition(
        "permission",
        CreatePermissionRequest(
            stable_key=key, display_name=action, resource_type="task", action=action
        ),
    )
    for actor in (c.worker, c.operator):
        identity.assign_permission(
            actor.actor_id,
            AssignPermissionRequest(
                permission_id=grant.id,
                effect="allow",
                resource_type="task",
                resource_id=c.policy.task_id,
            ),
        )


@pytest.fixture
def native(candidate, scheduled_repo, tmp_path, request, monkeypatch):
    if getattr(request, "param", None) == "installed":
        return installed_run(candidate, scheduled_repo, tmp_path, monkeypatch)
    c = candidate
    head = scheduled_repo("rev-parse", "HEAD")
    c.policy = c.policy.model_copy(update={"base_sha": head})
    c.reservation = c.reservation.model_copy(update={"base_sha": head})
    plan = c.service.preview(c.worker, c.reservation)
    c.reservation = c.reservation.model_copy(update={"expected_plan_hash": plan.plan_hash})
    permission(c, "self_build.git.inspect", "git_inspect")
    permission(c, "self_build.workspace.materialize", "materialize")
    permission(c, "self_build.workspace.source_edit", "source_edit")
    permission(c, "self_build.git.commit.prepare", "commit_prepare")
    intent = start(c)
    c.target = tmp_path / "worktrees" / plan.worktree_key
    c.profile = asyncio.run(fixture_coding_profile(c.app, c.target, "c" * 64))
    from app.development_validation.planner import POLICY_DIGEST, PUBLICATION
    from app.models.operational_authorization import RuntimeGrantLimits

    scope = configure(c, attest=False, coding_profiles=(c.profile,))
    configure(
        c,
        coding_profiles=(c.profile,),
        runtime_grants=RuntimeGrantLimits(lifetime_seconds=300, maximum_renewals=16),
        source_validation=scope.source_validation.model_copy(
            update={
                "validation_policy_sha256": POLICY_DIGEST,
                "allowed_gates": PUBLICATION,
                "lifetime_seconds": 1800,
            }
        ),
    )
    c.approval = c.authorization.issue_standing(c.worker, intent)
    work, grant, reservation = reserve(c, intent, c.approval)
    c.use = UseRuntimeGrant(
        **work.model_dump(exclude={"runtime_grant_id"}), grant_id=grant.grant_id
    )
    c.workspace_id = reservation.workspace_id
    c.development = OperatingDevelopment(c.app)
    return c


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_standing_native_checkout_resumes_original_decisions_without_operator_or_duplicate(native):
    c = native
    actor = c.worker
    for changed in ({"grant_id": "bad"}, {"lease_token": "bad"}, {"base_sha": "b" * 40}):
        with pytest.raises(DomainError):
            c.development.materialize(actor, c.workspace_id, c.use.model_copy(update=changed))
    assert not c.target.exists()
    created = c.development.materialize(actor, c.workspace_id, c.use)
    assert (c.target / DOC).read_bytes() == b"Original description\n"
    assert OperatingDevelopment(c.app).materialize(actor, c.workspace_id, c.use) == created
    with c.app.state.repository.session_factory() as session:
        records = session.scalars(
            select(AuditEventRow).where(
                AuditEventRow.event_type.in_(
                    ("self_build.git_inspection.approved", "self_build.workspace_creation.approved")
                )
            )
        ).all()
        assert len(records) == 2
        assert all(row.actor == DECISION_ISSUER for row in records)
        assert all(c.use.lease_token not in str(row.payload) for row in records)
    c.authorization.revoke(
        c.operator,
        c.approval.policy_id,
        RevokeOperatingPolicy(expected_policy_sha256=c.approval.policy_sha256),
    )
    with pytest.raises(DomainError):
        c.app.state.self_build_creation_service.create(actor, c.workspace_id, created)
    assert (c.target / DOC).read_bytes() == b"Original description\n"


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("step", ["inspection", "creation"])
def test_cancel_during_checkout_challenge_stops_next_effect(native, monkeypatch, step):
    from app.operating_development import GrantMonitor
    from tests.test_standing_authorization import cancel_during_check

    c = native
    monitor = GrantMonitor(c.app, c.worker, c.use)
    service = c.development.git if step == "inspection" else c.development.creator
    original = service.fence
    challenge = service.operator
    returned = []
    blocked = []

    def install(block):
        def delayed(*args):
            challenge(*args)
            if in_fence and not blocked:
                blocked.append(True)
                block()

        in_fence = []

        def fence(*args, **kwargs):
            in_fence.append(True)
            try:
                result = original(*args, **kwargs)
                if blocked:
                    returned.append(True)
                    raise DomainError("TEST_REACHED_NEXT_EFFECT", "Late checkout", 409)
                return result
            finally:
                in_fence.pop()

        monkeypatch.setattr(service, "operator", delayed)
        monkeypatch.setattr(service, "fence", fence)

    asyncio.run(
        cancel_during_check(
            lambda: monitor.run(c.development.materialize, c.worker, c.workspace_id, monitor),
            install,
        )
    )
    assert blocked == [True] and not returned
    assert not c.target.exists()


@pytest.mark.parametrize("revoke", ["stop", "installation"])
@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_revocation_between_inspection_and_creation_prevents_materialization(
    native, monkeypatch, revoke
):
    c = native
    git = c.app.state.self_build_git_service
    original = git.inspect
    valid = True

    def live():
        if not valid:
            raise DomainError("INSTALLATION_WITHDRAWN", "Installation withdrawn.", 403)

    c.authorization.runtime_installation = (c.trust, live)

    def stop_after_inspection(*args):
        nonlocal valid
        result = original(*args)
        if revoke == "installation":
            valid = False
            return result
        with c.app.state.task_leases._write() as session:
            session.get(SystemStateRow, 1).emergency_stop = True
        return result

    monkeypatch.setattr(git, "inspect", stop_after_inspection)
    with pytest.raises(DomainError) as error:
        c.development.materialize(c.worker, c.workspace_id, c.use)
    if revoke == "installation":
        assert not valid and error.value.code == "INSTALLATION_WITHDRAWN"
    assert not c.target.exists()


# The native Windows preparation runs several fully fenced Git inspections.
@pytest.mark.timeout(1350)
@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_scheduled_worker_edits_and_prepares_exact_commit_without_operator(native):
    import httpx

    from app.models.development_agent import ContextSelection
    from app.models.development_dispatch import DevelopmentLimits
    from tests.test_development_agent import proposal
    from tests.test_development_execution import local_worker

    c = native
    from app.development_agent.standing_worker import active_monitor
    from app.operating_development import GrantMonitor

    monitor = GrantMonitor(c.app, c.worker, c.use)
    created = asyncio.run(monitor.run(c.development.materialize, c.worker, c.workspace_id, monitor))
    selection = ContextSelection(paths=(DOC,))
    endpoint = "http://127.0.0.1:11434"
    limits = DevelopmentLimits(
        provider="ollama",
        model="coding-model",
        local_endpoint=endpoint,
        coding_profile_sha256=c.profile,
        queued_for_worker=True,
        completion_criteria=("The accessor returns the configured value.",),
    )
    calls = []

    async def run():
        def transport(request):
            if request.url.path == "/api/tags":
                return httpx.Response(
                    200, json={"models": [{"name": "coding-model", "digest": "c" * 64}]}
                )
            assert request.url.path == "/api/chat"
            assert c.use.lease_token not in request.content.decode()
            calls.append(request)
            result = proposal(
                context,
                files=(
                    dict(
                        operation="modify",
                        path=DOC,
                        before_digest=sha256(b"Original description\n").hexdigest(),
                        text="Revised description\n",
                    ),
                ),
            )
            return httpx.Response(
                200,
                json={
                    "model": "coding-model",
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 100,
                    "eval_count": 200,
                    "message": {"role": "assistant", "content": result.model_dump_json()},
                },
            )

        async with httpx.AsyncClient(
            base_url=endpoint, transport=httpx.MockTransport(transport), trust_env=False
        ) as provider:
            worker = local_worker(c.app, provider)
            c.app.state.development_executor = worker
            context = await monitor.run(
                worker.dispatches.reader.inspect, c.worker, c.workspace_id, created, selection
            )
            args = (c.worker, c.workspace_id, monitor, created, selection)
            for changed in (
                {"allow_delete": True},
                {"coding_profile_sha256": "3" * 64},
                {"maximum_dispatches": 8},
                {"queued_for_worker": False},
            ):
                with pytest.raises(DomainError):
                    c.development.admit(*args, limits.model_copy(update=changed))
            with pytest.raises(DomainError):
                c.development.admit(
                    *args[:-1], ContextSelection(paths=("apps/api/app/routine_changes.py",)), limits
                )
            admitted = await monitor.run(c.development.admit, *args, limits)
            assert admitted.approved_by == DECISION_ISSUER
            iteration = await worker.run_once(c.use.worker_id, c.worker)
            assert iteration.state == "awaiting_source_approval"
            assert (c.target / DOC).read_bytes() == b"Original description\n"
            prepared = await c.development.prepare(
                c.worker,
                c.workspace_id,
                active_monitor(worker, c.worker, c.workspace_id, created).current,
                created,
                iteration.dispatch_id,
            )
            assert prepared.selection == (DOC,)
            assert prepared.metadata.author.name == "JARVIS"
            assert (c.target / DOC).read_bytes() == b"Revised description\n"
            assert len(calls) == 1
            with c.app.state.repository.session_factory() as session:
                expected = {
                    "development.admitted",
                    "self_build.source_mutation.approved",
                    "self_build.commit_preparation.inspection_approved",
                    "self_build.commit_preparation.approved",
                }
                records = session.scalars(
                    select(AuditEventRow).where(AuditEventRow.event_type.in_(expected))
                ).all()
                assert {record.event_type for record in records} == expected
                assert all(record.actor == DECISION_ISSUER for record in records)
                assert all(c.use.lease_token not in str(record.payload) for record in records)

    asyncio.run(run())


def installed_run(c, git, tmp_path, monkeypatch):
    """Start the reviewed child via the worker, without importing a manual run or approval."""
    from app import operating_worker
    from app.autonomous_worker import __main__ as launcher
    from app.autonomous_worker.provisioning import _find_permission, configure_task_actor
    from app.db.models import TaskLeaseRow
    from app.development_agent.standing_start import start_reviewed_child
    from app.development_validation.planner import POLICY_DIGEST, PUBLICATION
    from app.models.improvement_schedule import ImprovementSchedulePolicy
    from app.models.operational_authorization import RuntimeGrantLimits, StandingIntent
    from app.models.self_build import WorkspaceIntent
    from app.operating_installation import attest_pending
    from app.validation_journal.worker_verification import confirmation
    from tests.test_automatic_installation import machine
    from tests.test_development_execution import local_worker
    from tests.test_standing_authorization import attest_review

    state, actor = c.app.state, c.worker
    review = asyncio.run(
        test_improvement_schedule.accepted_scheduled_development(
            c.app, tmp_path, "Add a reusable value accessor that returns the configured value."
        )
    )
    task_id = review.developmentTaskId
    head = git("rev-parse", "HEAD")
    c.policy = c.policy.model_copy(update={"base_sha": head, "task_id": task_id})
    assert configure_task_actor(c.app, task_id, actor.stable_key) == actor.actor_id
    identity = state.identity_service
    for agent, key, target in (
        (actor, "results.read", review.taskId),
        (actor, "self_build.workspace", task_id),
        (c.operator, "runtime.read", task_id),
        (c.operator, "runtime.execute", task_id),
        (c.operator, "self_build.workspace", task_id),
    ):
        identity.assign_permission(
            agent.actor_id,
            AssignPermissionRequest(
                permission_id=_find_permission(identity, key).id,
                effect="allow",
                resource_type="task",
                resource_id=target,
            ),
        )
    permission(c, "self_build.git.inspect", "git_inspect")
    permission(c, "self_build.workspace.materialize", "materialize")
    permission(c, "self_build.workspace.source_edit", "source_edit")
    permission(c, "self_build.git.commit.prepare", "commit_prepare")
    c.profile = asyncio.run(
        fixture_coding_profile(c.app, tmp_path / "worktrees" / "profile", "c" * 64)
    )
    sensor = machine(c, attest=False)
    scope = c.trust.standing
    scope = scope.model_copy(
        update={
            "coding_profiles": (c.profile,),
            "draft_publication": None,
            "runtime_grants": RuntimeGrantLimits(lifetime_seconds=300, maximum_renewals=16),
            "source_validation": scope.source_validation.model_copy(
                update={
                    "validation_policy_sha256": POLICY_DIGEST,
                    "allowed_gates": PUBLICATION,
                    "lifetime_seconds": 1800,
                }
            ),
        }
    )
    sensor.trust = c.trust = c.trust.model_copy(update={"standing": scope})
    settings = state.settings
    settings.operating_verifier_trust_json = c.trust.model_dump_json()
    settings.autonomous_worker_actor_id = actor.actor_id
    settings.autonomous_worker_max_concurrency = 1
    settings.autonomous_worker_enabled = True
    settings.model_execution_mode = "local_only"
    settings.improvement_schedule_json = ImprovementSchedulePolicy(
        enabled=True,
        actor_id=actor.actor_id,
        repo_sha=head,
        configuration_fingerprint="a" * 64,
        safety_fingerprint="b" * 64,
        auto_admit=True,
        queue_planning=True,
    ).model_dump_json()
    settings.remote_control_enabled = False
    settings.remote_operator_token = None
    state.remote_control_service = None
    c.authorization.runtime_installation = None
    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    launcher._install_worker(c.app, operating_worker.installation(c.app))
    executor = local_worker(c.app, None)
    state.development_executor = executor
    owner = state.task_leases.register_worker("installed", "installed", 3600)
    from app.model_providers.ollama import OllamaProvider

    async def installed_catalog(provider):
        return {"models": [{"name": "coding-model", "digest": "c" * 64}]}

    with monkeypatch.context() as preflight:
        preflight.setattr(OllamaProvider, "_model_catalog", installed_catalog)
        assert asyncio.run(start_reviewed_child(executor, actor, owner.id, c.trust)) is None
        attest_review(c)
        run_id = asyncio.run(start_reviewed_child(executor, actor, owner.id, c.trust))
    assert run_id
    with state.task_leases.session_factory() as session:
        token = session.get(TaskLeaseRow, task_id).lease_token
    workspace = WorkspaceIntent(
        repository_id=scope.repository_id, runtime_run_id=run_id, base_sha=head
    )
    plan = c.service.preview(actor, workspace)
    intent = StandingIntent(
        **workspace.model_dump(),
        expected_plan_hash=plan.plan_hash,
        worker_id=owner.id,
        lease_token=token,
    )
    c.target = tmp_path / "worktrees" / plan.worktree_key
    c.approval = c.authorization.issue_standing(actor, intent)
    assert attest_pending(sensor) == 1
    c.development = OperatingDevelopment(c.app)
    reserved, c.use = c.development.reserve(actor, intent)
    c.workspace_id = reserved.workspace_id
    return c


@pytest.mark.timeout(1350)
@pytest.mark.parametrize(
    "workspace,native",
    [("scheduled_development", "legacy"), ("delegated_runtime", "installed")],
    indirect=True,
)
def test_worker_consumes_owned_scheduled_run_and_stops_at_protected_validation(native, monkeypatch):
    import httpx

    from app.development_agent import standing_worker
    from app.development_agent.native_queue import QUEUED
    from app.development_agent.native_validation import configure_commit_validation
    from app.development_validation.evidence import ReceiptVerifier
    from app.operating_source_validation import SOURCE_DECISION
    from tests.test_development_agent import proposal
    from tests.test_development_execution import local_worker

    c = native
    permission(c, "self_build.git.commit.create", "commit_create")
    native_commit = c.app.state.self_build_native_commit_service
    measured = native_commit.measured
    queue_commit = standing_worker._queue_commit
    renewed = []
    preview = native_commit.preview
    enqueue_checks = []

    def verify_at_enqueue(actor, workspace_id, request):
        if hasattr(request, "approval_id"):
            enqueue_checks.append(request.approval_id)
        return preview(actor, workspace_id, request)

    monkeypatch.setattr(native_commit, "preview", verify_at_enqueue)

    def queue_with_renewal(
        worker, actor, workspace_id, authority, dispatch_id, monitor, preparation
    ):
        def measure(actor, workspace_id, body, callback=None, *, request=None):
            if callback is not None and request is not None:
                original = callback

                def callback(*args):
                    if monitor.current.grant_id == request.grant_id:
                        monitor.renew()
                    assert monitor.current.grant_id != request.grant_id
                    renewed.append(True)
                    return original(*args)

            return measured(actor, workspace_id, body, callback, request=request)

        monkeypatch.setattr(native_commit, "measured", measure)
        return queue_commit(
            worker, actor, workspace_id, authority, dispatch_id, monitor, preparation
        )

    monkeypatch.setattr(standing_worker, "_queue_commit", queue_with_renewal)
    calls = []
    import re
    from types import SimpleNamespace

    def transport(request):
        if request.url.path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": "coding-model", "digest": "c" * 64}]}
            )
        assert request.url.path == "/api/chat"
        calls.append(request.url.path)
        assert c.use.lease_token not in request.content.decode()
        result = proposal(
            SimpleNamespace(
                context_hash=re.search(
                    r"The exact context_hash is ([0-9a-f]{64})", request.content.decode()
                )[1]
            ),
            files=(
                dict(
                    operation="modify",
                    path=DOC,
                    before_digest=sha256(b"Original description\n").hexdigest(),
                    text="Revised description\n",
                ),
            ),
        )
        return httpx.Response(
            200,
            json={
                "model": "coding-model",
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 200,
                "message": {"role": "assistant", "content": result.model_dump_json()},
            },
        )

    async def run():
        async with httpx.AsyncClient(
            base_url="http://127.0.0.1:11434",
            transport=httpx.MockTransport(transport),
            trust_env=False,
        ) as provider:
            worker = local_worker(c.app, provider)
            c.app.state.development_executor = worker
            monkeypatch.setattr(
                "app.development_agent.execution.resources_available", lambda path: True
            )
            installed = c.app.state.remote_control_service is None
            journal = (
                c.app.state.development_validation_journal_service
                if installed
                else configure_commit_validation(c.app, receipt_verifier=ReceiptVerifier({}))
            )
            assert await worker.run_once("another-worker", c.worker) is None
            assert not c.target.exists()
            iteration = await worker.run_once(c.use.worker_id, c.worker)
            assert iteration is not None
            assert iteration.state == "awaiting_source_approval"
            assert (c.target / DOC).read_bytes() == b"Original description\n"
            assert await worker.run_once(c.use.worker_id, c.worker) is None
            assert (c.target / DOC).read_bytes() == b"Revised description\n"
            assert renewed == [True]
            assert len(enqueue_checks) == 1
            with c.app.state.repository.session_factory() as session:
                rows = session.scalars(
                    select(AuditEventRow).where(
                        AuditEventRow.event_type.in_((QUEUED, SOURCE_DECISION))
                    )
                ).all()
                assert {row.event_type for row in rows} == {QUEUED, SOURCE_DECISION}
                assert all(row.actor == DECISION_ISSUER for row in rows)
                assert all(c.use.lease_token not in str(row.payload) for row in rows)
                selection = next(
                    row.payload["payload"]["selection"] for row in rows if row.event_type == QUEUED
                )
            snapshot = journal.read(c.worker, c.workspace_id, selection["validation_journal_id"])
            assert snapshot.state == "prepared"
            assert (
                snapshot.intent.plan.execution_plan_hash
                == selection["validation_execution_plan_hash"]
            )
            if installed:
                assert c.app.state.remote_control_service is None
                assert c.app.state.settings.remote_operator_token is None
                # A caught error after persisting an intent must not look like a
                # successful handoff to the independently reopened controller.
                assert journal._checkpoint(c.worker, snapshot)[0] is not None
                _assert_reopened_protected_queue(c, snapshot, selection, monkeypatch)
                c.authorization.runtime_installation = None
            else:
                c.authorization.revoke(
                    c.operator,
                    c.approval.policy_id,
                    RevokeOperatingPolicy(expected_policy_sha256=c.approval.policy_sha256),
                )
            assert await worker.run_once(c.use.worker_id, c.worker) is None
            assert calls == ["/api/chat"]

    asyncio.run(run())


def _assert_reopened_protected_queue(c, snapshot, selection, monkeypatch):
    """Use a separate controller engine without inheriting worker services or its router."""
    import json
    from contextlib import nullcontext
    from types import SimpleNamespace

    from app.models.validation_journal import JournalRequest
    from app.validation_journal import maintenance_entry as entry
    from app.validation_journal.worker_verification import worker_database

    settings = c.app.state.settings
    profile = entry.ProtectedRuntimeProfile(
        database=worker_database(c.app),
        database_owner="S-1-5-21-1-2-3-1001",
        operator_id=c.trust.standing.sponsor_id,
        repositories=json.loads(settings.self_build_repositories_json),
        git_executable=Path(settings.self_build_git_executable),
        git_sha256=settings.self_build_git_sha256,
        collector_id="fixture",
        receipt_key_id="key-1",
        operating_verifier_trust=c.trust,
    )
    request = JournalRequest(
        worker_id=c.use.worker_id,
        lease_token=c.use.lease_token,
        approval_id=snapshot.intent.owner.approval_id,
        expected_plan_hash=snapshot.intent.plan.execution_plan_hash,
    )
    live = True

    def authority_check():
        if not live:
            entry.refuse()

    with monkeypatch.context() as fixture:
        fixture.setattr(entry, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=True)))
        fixture.setattr(entry, "windows_directory", lambda *a, **kw: nullcontext(1))
        fixture.setattr(entry, "private_windows_acl", lambda *a: None)
        fixture.setattr(entry, "private_acl", lambda *a: None)
        fixture.setattr(entry, "WindowsCollectorKey", lambda: lambda: b"k" * 32)
        with entry._open_protected_journal(profile, authority_check=authority_check) as journal:
            state = journal.app.state
            assert state.engine is not c.app.state.engine
            assert state.development_model_router is None
            with pytest.raises(DomainError) as disabled:
                state.development_executor.enabled()
            assert disabled.value.code == "DEVELOPMENT_EXECUTION_DISABLED"
            actor = journal.runtime.authenticate_actor(c.worker.actor_id)
            reopened = journal.read(actor, c.workspace_id, snapshot.intent.journal_id)
            assert reopened == snapshot
            assert journal._checkpoint(actor, reopened)[0] is not None
            with journal.repository.sessions() as session:
                row, _, plan = journal._fence(
                    actor, c.workspace_id, request, session, advancing=True
                )
                assert plan == snapshot.intent.plan
                with pytest.raises(DomainError) as changed:
                    journal.state_reader.read_for_queue(
                        row, session, selection["queue_id"], dispatch_id="different"
                    )
                assert changed.value.code == "DEVELOPMENT_NATIVE_VALIDATION_CONFLICT"
                live = False
                with pytest.raises(DomainError):
                    journal._fence(actor, c.workspace_id, request, session)
            assert state.development_model_router is None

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
    pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True),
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
def native(candidate, scheduled_repo, tmp_path):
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


@pytest.mark.parametrize("revoke", ["stop", "installation"])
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


@pytest.mark.timeout(1350)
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
            journal = configure_commit_validation(c.app, receipt_verifier=ReceiptVerifier({}))
            assert await worker.run_once("another-worker", c.worker) is None
            assert not c.target.exists()
            iteration = await worker.run_once(c.use.worker_id, c.worker)
            assert iteration is not None
            assert iteration.state == "awaiting_source_approval"
            assert (c.target / DOC).read_bytes() == b"Original description\n"
            assert await worker.run_once(c.use.worker_id, c.worker) is None
            assert (c.target / DOC).read_bytes() == b"Revised description\n"
            assert renewed == [True]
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
            c.authorization.revoke(
                c.operator,
                c.approval.policy_id,
                RevokeOperatingPolicy(expected_policy_sha256=c.approval.policy_sha256),
            )
            assert await worker.run_once(c.use.worker_id, c.worker) is None
            assert calls == ["/api/chat"]

    asyncio.run(run())

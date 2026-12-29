"""Verified local review uses real policy and journal records in temporary databases."""

import asyncio
from types import SimpleNamespace

import pytest

from app.autonomous_worker import __main__ as worker
from app.core.errors import DomainError
from app.development_validation.evidence import ReceiptVerifier, build_execution_plan
from app.models.operational_authorization import MachineInstallationTrust
from tests.test_protected_worker import enrolled as enrolled
from tests.test_standing_authorization import candidate as candidate
from tests.test_standing_authorization import live_deadline as live_deadline
from tests.test_standing_authorization import workspace as workspace
from tests.test_validation_evidence import KEY, state


@pytest.mark.asyncio
async def test_recovered_review_ends_outer_poll_before_unrelated_queued_planning(
    tmp_path, monkeypatch
):
    from tests.test_autonomous_worker import FakeRouter, worker_fixture
    from tests.test_development_execution import local_worker

    router = FakeRouter([])
    app, client, _, owner = worker_fixture(tmp_path, router=router)
    try:
        service = app.state.autonomous_worker_service
        executor = local_worker(app, None)
        service.development_executor = executor
        calls = []

        def confirmed(worker, worker_id, actor):
            assert worker is executor and worker_id == owner.id
            calls.append(actor.actor_id)
            return True

        def unexpected(*args, **kwargs):
            pytest.fail("confirmed review must consume this poll")

        monkeypatch.setattr("app.development_agent.execution.resources_available", lambda _: True)
        monkeypatch.setattr("app.development_agent.native_queue.confirm_review_handoffs", confirmed)
        monkeypatch.setattr(executor, "enabled", unexpected)
        monkeypatch.setattr(service, "tool_executor", SimpleNamespace(run_once=unexpected))
        monkeypatch.setattr(service, "coordinator", SimpleNamespace(run_available=unexpected))
        monkeypatch.setattr(service, "_acquire_work", unexpected)
        monkeypatch.setattr(router, "execute", unexpected)
        assert await service.run_once(owner.id) is None
        assert calls == [app.state.settings.autonomous_worker_actor_id]
        assert not router.requests
        assert app.state.repository.tasks["task-demo"].status == "queued"
        run = app.state.agent_runtime_service.repository.load_run("run-autonomous-1")
        assert run.state == "queued" and run.active_attempt_id is None
    finally:
        client.__exit__(None, None, None)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("outcome", ["lost_confirmation", "rejected"])
def test_verified_local_review_settles_only_the_original_lease(
    enrolled, candidate, monkeypatch, outcome
):
    """Real policy, signed journal, lease, runtime and restart. Git and guest are fixtures."""
    from sqlalchemy import select

    from app import operating_worker
    from app.db.models import AuditEventRow, TaskLeaseRow, TaskRow
    from app.development_agent import native_queue, standing_worker
    from app.development_agent.native_validation import QueuedCommitStateReader
    from app.development_agent.source_validation_approval import approve_policy_source_validation
    from app.development_validation.planner import POLICY_DIGEST, PUBLICATION
    from app.models.agent_runtime import ConfirmPauseCommand
    from app.models.development_validation import FileChange
    from app.models.operational_authorization import (
        ApproveOperatingSourceValidation,
        RuntimeGrantLimits,
    )
    from app.models.validation_journal import JournalRequest
    from app.operating_development import OperatingDevelopment
    from app.operating_installation import attest_pending
    from app.operational_authorization import DECISION_ISSUER
    from app.self_build.native_validation_state import NativeValidationStateReader
    from app.self_build.policy import digest
    from app.validation_journal.worker_verification import confirmation
    from tests.test_development_execution import local_worker
    from tests.test_standing_authorization import DOC, attest_review, start
    from tests.test_validation_journal import finalize_fixture

    c, app = candidate, candidate.app
    intent = start(c)
    config = enrolled.trust.model_dump(mode="json")
    config["standing"]["source_validation"].update(
        validation_policy_sha256=POLICY_DIGEST, allowed_gates=PUBLICATION, lifetime_seconds=1800
    )
    config["standing"]["runtime_grants"] = RuntimeGrantLimits(
        lifetime_seconds=300, maximum_renewals=10
    ).model_dump()
    c.trust = enrolled.trust = MachineInstallationTrust.model_validate(config)
    app.state.settings.operating_verifier_trust_json = c.trust.model_dump_json()
    monkeypatch.setattr(operating_worker, "exchange", confirmation)
    worker._install_worker(app, operating_worker.installation(app))
    attest_review(c)
    c.authorization.issue_standing(c.worker, intent)
    assert attest_pending(enrolled) == 1
    reservation, use = OperatingDevelopment(app).reserve(c.worker, intent)
    workspace_id = reservation.workspace_id
    executor = app.state.development_executor = local_worker(app, None)
    journal = app.state.development_validation_journal_service
    journal.verifier = ReceiptVerifier({("fixture", "key-1"): KEY})
    runtime = app.state.agent_runtime_service
    run = runtime.read_run_authorized(use.runtime_run_id, c.worker)
    task_id = run.specification.task_id
    with app.state.task_leases._write() as session:
        grant, _ = app.state.operating_runtime_grants.require(
            session, c.worker, use, use.grant_id, "workspace.develop"
        )
    assert "github.draft" not in grant.record.plan.uses
    assert getattr(app.state, "github_publication_service", None) is None
    current = state().model_copy(
        update={
            "base_sha": use.base_sha,
            "head_sha": "e" * 40,
            "changes": (
                FileChange(
                    path=DOC,
                    before_hash="a" * 64,
                    after_hash="b" * 64,
                    before_mode="100644",
                    after_mode="100644",
                ),
            ),
        }
    )
    plan = build_execution_plan(current, boundary="publication")
    selection = SimpleNamespace(
        queue_id="c" * 64,
        dispatch_id="d" * 64,
        refs={
            "command_id": "local-commit",
            "worker_id": use.worker_id,
            "approval_id": "approval",
            "expected_plan_hash": "a" * 64,
        },
        kind="commit",
        actor_id=c.worker.actor_id,
        queued_by=DECISION_ISSUER,
        task_id=task_id,
        workspace_id=workspace_id,
        runtime_run_id=use.runtime_run_id,
        attempt_id=run.active_attempt_id,
        validation_journal_id="pre-commit",
        validation_execution_plan_hash=build_execution_plan(
            current.model_copy(update={"head_sha": use.base_sha}), boundary="publication"
        ).execution_plan_hash,
    )
    commit = SimpleNamespace(
        state="checkpointed",
        command_id="local-commit",
        original_approval_id="approval",
        plan=SimpleNamespace(
            plan_hash="a" * 64,
            preparation=SimpleNamespace(
                plan=SimpleNamespace(
                    proposal=SimpleNamespace(
                        prospective_commit_sha=current.head_sha,
                        parent_sha=use.base_sha,
                        original_base_sha=use.base_sha,
                        repository_identity=current.repository_identity,
                        files=(
                            SimpleNamespace(
                                path=DOC,
                                before=SimpleNamespace(sha256="a" * 64, mode="100644"),
                                after=SimpleNamespace(sha256="b" * 64, mode="100644"),
                            ),
                        ),
                    )
                )
            ),
        ),
    )
    monkeypatch.setattr(standing_worker.NativeCommitJournal, "read", lambda *a: commit)
    monkeypatch.setattr(
        native_queue, "selected", lambda *a, **kw: None if a[5] == "publication" else selection
    )
    from datetime import UTC, datetime, timedelta

    root = SimpleNamespace(
        admitted_at=datetime.now(UTC),
        approved_by=DECISION_ISSUER,
        plan=SimpleNamespace(
            limits=SimpleNamespace(maximum_seconds=600, queued_for_worker=True),
            worker_id=use.worker_id,
            lease_fingerprint=digest(use.lease_token),
            attempt_id=run.active_attempt_id,
        ),
    )
    monkeypatch.setattr(native_queue, "checked_queue", lambda *a, **kw: root)
    monkeypatch.setattr(executor.dispatches, "document", lambda *a: (root, "f" * 64))
    namespace = SimpleNamespace(pinned=False, changed=False)

    # Exercise the real queue reader, commit-plan matching and callback chain.
    # Only the native history, owned queue selection and physical pins are fixtures.
    history = SimpleNamespace(
        current=commit,
        original=commit,
        source_snapshot=SimpleNamespace(current_inventory=()),
    )
    monkeypatch.setattr(standing_worker.NativeCommitJournal, "history", lambda *a: history)

    def binding(reader, row, session):
        assert row.id == workspace_id
        return c.worker, use, selection, SimpleNamespace(**selection.refs)

    def capture(reader, actor, workspace, command, *, finalize):
        assert actor == c.worker and workspace == workspace_id and command == commit.command_id
        # Emergency stop and grant renewal must be able to acquire their own
        # writer while the potentially slow source/metadata scan is in progress.
        with app.state.task_leases._write() as independent:
            assert independent.in_transaction()

        def guard(*, check_authority=True):
            assert namespace.pinned
            if namespace.changed:
                raise DomainError("DEVELOPMENT_NATIVE_SOURCE_CONFLICT", "changed", 409)

        assert not namespace.pinned
        namespace.pinned = True
        try:
            result = finalize(current, history, None, guard)
            guard()
            return result
        finally:
            namespace.pinned = False

    monkeypatch.setattr(QueuedCommitStateReader, "_binding", binding)
    monkeypatch.setattr(NativeValidationStateReader, "capture", capture)
    approval = approve_policy_source_validation(
        app,
        c.worker,
        workspace_id,
        selection.dispatch_id,
        ApproveOperatingSourceValidation(
            **use.model_dump(),
            queue_id=selection.queue_id,
            expected_execution_plan_hash=plan.execution_plan_hash,
            committed_head=True,
        ),
    )
    request = JournalRequest(
        expected_plan_hash=plan.execution_plan_hash,
        approval_id=approval.approval_id,
        worker_id=use.worker_id,
        lease_token=use.lease_token,
    )
    if outcome == "lost_confirmation":
        from app.autonomous_worker.provisioning import _find_permission
        from app.identity import service as identity
        from app.models.identity import AssignPermissionRequest

        initial = journal.prepare(c.worker, workspace_id, request)
        permissions = app.state.identity_service
        denied_at = datetime.now(UTC) + timedelta(hours=1)
        permissions.assign_permission(
            c.worker.actor_id,
            AssignPermissionRequest(
                permission_id=_find_permission(permissions, "self_build.workspace").id,
                effect="deny",
                resource_type="task",
                resource_id=task_id,
                starts_at=denied_at,
            ),
        )
        emit = journal._emit

        def advance_after_delay(fault):
            with monkeypatch.context() as delay:

                def slow_projection(*args, **kwargs):
                    emit(*args, **kwargs)
                    if fault == "budget":
                        delay.setattr(
                            root, "admitted_at", datetime.now(UTC) - timedelta(seconds=601)
                        )
                    else:
                        delay.setattr(identity, "now", lambda: denied_at)

                delay.setattr(journal, "_emit", slow_projection)
                with pytest.raises(DomainError) as refused:
                    journal.begin_next_gate(
                        c.worker, workspace_id, request, initial.intent.journal_id
                    )
                assert refused.value.code == (
                    "DEVELOPMENT_BUDGET_EXHAUSTED"
                    if fault == "budget"
                    else "SELF_BUILD_PERMISSION_DENIED"
                )
            assert journal.read(c.worker, workspace_id, initial.intent.journal_id) == initial

        advance_after_delay("budget")
        advance_after_delay("executor")

    finalized = finalize_fixture(
        (app, c.worker, None, journal, workspace_id, request),
        failure_kind="watchdog" if outcome == "rejected" else None,
    )
    assert finalized.state == "finalized"

    prepare = journal.prepare

    def pinned_prepare(*args, **kwargs):
        # Never release the measured source between the policy decision and
        # the journal's own, independently authorized transaction.
        assert namespace.pinned
        return prepare(*args, **kwargs)

    monkeypatch.setattr(journal, "prepare", pinned_prepare)

    def deliver(active_grant=grant):
        return standing_worker._validation(
            executor,
            c.worker,
            workspace_id,
            request,
            selection.dispatch_id,
            SimpleNamespace(current=use, grant=active_grant),
            selection,
        )

    def handoffs(session):
        return session.scalars(
            select(AuditEventRow).where(
                AuditEventRow.event_type == "development.local_validation_review_handoff"
            )
        ).all()

    if outcome == "rejected":
        with pytest.raises(DomainError) as failed:
            deliver()
        assert failed.value.code == "DEVELOPMENT_LOCAL_VALIDATION_REQUIRED"
        with app.state.repository.session_factory() as session:
            assert session.get(TaskLeaseRow, task_id).lease_token == use.lease_token
            assert session.get(TaskRow, task_id).status == "in_progress"
            assert not handoffs(session)
        return

    # Neither a missing required publisher nor a different committed head can
    # be converted to the local, non-publishing path.
    publication = SimpleNamespace(
        record=SimpleNamespace(plan=SimpleNamespace(uses={"github.draft"}))
    )
    with pytest.raises(DomainError) as missing:
        deliver(publication)
    assert missing.value.code == "GITHUB_PUBLICATION_UNCONFIGURED"
    with monkeypatch.context() as changed:
        changed.setattr(commit.plan.preparation.plan.proposal, "prospective_commit_sha", "d" * 40)
        with pytest.raises(DomainError) as mismatch:
            deliver()
        assert mismatch.value.code == "DEVELOPMENT_NATIVE_SOURCE_CONFLICT"
    with app.state.repository.session_factory() as session:
        assert session.get(TaskLeaseRow, task_id).lease_token == use.lease_token
        assert session.get(TaskRow, task_id).status == "in_progress"
        assert not handoffs(session)
    assert runtime.read_run_authorized(use.runtime_run_id, c.worker).state == run.state

    from app.operating_source_validation import OperatingSourceValidation

    require_live = OperatingSourceValidation.require_live
    grants = app.state.operating_runtime_grants
    require_current = grants.require_current_plan
    pause = app.state.task_leases.pause_for_review_in_session

    def assert_late_failure(fault):
        active = changed = False

        def last_check(self, *args, **kwargs):
            nonlocal active
            active = kwargs.get("expected_plan") is not None
            try:
                return require_live(self, *args, **kwargs)
            finally:
                active = False

        def delayed(*args, **kwargs):
            nonlocal changed
            grant = require_current(*args, **kwargs)
            if active and not changed and args[-1] == "source.validate":
                changed = True
                if fault == "budget":
                    patch.setattr(root, "admitted_at", datetime.now(UTC) - timedelta(seconds=601))
                elif fault == "drift":
                    patch.setattr(namespace, "changed", True)
            return grant

        def settle(*args, **kwargs):
            assert namespace.pinned
            pause(*args, **kwargs)
            if fault == "during_settlement":
                patch.setattr(namespace, "changed", True)

        store_audit = runtime.repository._store_audit

        def after_replay(*args, **kwargs):
            store_audit(*args, **kwargs)
            if fault == "after_replay":
                patch.setattr(namespace, "changed", True)
            elif fault == "late_budget":
                patch.setattr(root, "admitted_at", datetime.now(UTC) - timedelta(seconds=601))

        with monkeypatch.context() as patch:
            patch.setattr(runtime.repository, "_store_audit", after_replay)
            patch.setattr(OperatingSourceValidation, "require_live", last_check)
            patch.setattr(grants, "require_current_plan", delayed)
            patch.setattr(app.state.task_leases, "pause_for_review_in_session", settle)
            with pytest.raises(DomainError) as refused:
                deliver()
            assert changed and not namespace.pinned
            assert refused.value.code == (
                "DEVELOPMENT_BUDGET_EXHAUSTED"
                if fault in {"budget", "late_budget"}
                else "DEVELOPMENT_NATIVE_SOURCE_CONFLICT"
            )
        with app.state.repository.session_factory() as session:
            assert session.get(TaskLeaseRow, task_id).lease_token == use.lease_token
            assert session.get(TaskRow, task_id).status == "in_progress"
            assert not handoffs(session)
        assert runtime.read_run_authorized(use.runtime_run_id, c.worker).state == run.state

    for fault in ("after_replay", "late_budget", "budget", "drift", "during_settlement"):
        assert_late_failure(fault)

    handle = runtime.handle_authorized

    def disconnect(command, *args, **kwargs):
        if isinstance(command, ConfirmPauseCommand):
            raise ConnectionError("simulated loss after durable pause request")
        return handle(command, *args, **kwargs)

    with monkeypatch.context() as interrupted:
        interrupted.setattr(runtime, "handle_authorized", disconnect)
        with pytest.raises(ConnectionError):
            deliver()
    pending = runtime.read_run_authorized(use.runtime_run_id, c.worker)
    assert pending.state == "pause_requested"
    assert pending.pause_reason.code == "development_local_validation_review_required"
    assert pending.pause_reason.metadata["journalDigest"] == finalized.digest
    assert pending.pause_reason.metadata["headSha"] == current.head_sha
    with app.state.repository.session_factory() as session:
        task = session.get(TaskRow, task_id)
        assert (task.status, task.result) == (
            "under_review",
            "validation:" + finalized.intent.journal_id,
        )
        assert session.get(TaskLeaseRow, task_id) is None
        assert len(handoffs(session)) == 1
        assert use.lease_token not in str(handoffs(session)[0].payload)
        assert digest(use.lease_token) == finalized.intent.owner.lease_fingerprint
    restarted = local_worker(app, None)
    native_queue.confirm_review_handoffs(restarted, "different-worker", c.worker)
    assert runtime.read_run_authorized(use.runtime_run_id, c.worker) == pending
    with monkeypatch.context() as offline:
        offline.setattr(
            restarted, "enabled", lambda: pytest.fail("recovery must not require inference")
        )
        asyncio.run(restarted.run_once(use.worker_id, c.worker))
    paused = runtime.read_run_authorized(use.runtime_run_id, c.worker)
    assert paused.state == "paused" and paused.active_attempt_id == run.active_attempt_id
    native_queue.confirm_review_handoffs(restarted, use.worker_id, c.worker)
    assert runtime.read_run_authorized(use.runtime_run_id, c.worker) == paused
    with app.state.repository.session_factory() as session:
        assert session.get(TaskLeaseRow, task_id) is None and len(handoffs(session)) == 1

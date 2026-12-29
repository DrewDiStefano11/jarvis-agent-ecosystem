"""Native scheduled development can receive finite authority without operator round trips."""

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import func, select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, OutboxEventRow, SystemStateRow
from app.models.agent_runtime import BeginAttemptCommand, StartAttemptCommand
from app.models.operational_authorization import (
    OperatingDraftLimits,
    RevokeOperatingPolicy,
    RuntimeGrantIntent,
    RuntimeGrantLimits,
    RuntimeGrantRequest,
    SourceValidationLimits,
    StandingDevelopment,
    StandingIntent,
    VerifierTrust,
)
from app.operational_authorization import DECISION_ISSUER, POLICY_APPROVED
from app.self_build.policy import digest
from tests import test_self_build_workspaces
from tests.agent_runtime_testkit import ts
from tests.test_free_ai_capacity import capacity as capacity
from tests.test_operational_authorization import candidate as candidate
from tests.test_operational_authorization import (
    policy_request,
    reservation_request,
    signed_readback,
)
from tests.test_operational_authorization import workspace as workspace

DOC = "docs/premium-ui-shell.md"


@pytest.fixture(autouse=True)
def live_deadline(monkeypatch):
    original = test_self_build_workspaces.make_spec

    def current(**kwargs):
        return original(max_attempts=1, **kwargs).model_copy(
            update={"deadline": datetime.now(UTC) + timedelta(hours=2)}
        )

    monkeypatch.setattr(test_self_build_workspaces, "make_spec", current)


def start(c):
    service = c.app.state.agent_runtime_service
    actor = c.worker
    run = service.read_run_authorized(c.reservation.runtime_run_id, actor)
    service.handle_authorized(
        BeginAttemptCommand(
            run_id=run.specification.run_id,
            expected_run_version=run.version,
            command_id="standing-begin",
            timestamp=ts(3),
            executor_reference=c.reservation.worker_id,
        ),
        actor,
    )
    run = service.read_run_authorized(run.specification.run_id, actor)
    service.handle_authorized(
        StartAttemptCommand(
            run_id=run.specification.run_id,
            expected_run_version=run.version,
            command_id="standing-start",
            timestamp=ts(4),
            attempt_id=run.active_attempt_id,
        ),
        actor,
    )
    return StandingIntent(**c.reservation.model_dump(exclude={"approval_id"}))


def attest_review(c, task_id=None):
    from app.operating_standing import accept_review, review_message

    task_id = task_id or c.policy.task_id
    with c.app.state.repository.session_factory() as session:
        message = review_message(c.authorization, session, task_id, c.trust)
    signature = c.review_key.sign(message).hex()
    receipt = accept_review(c.authorization, task_id, signature)
    assert accept_review(c.authorization, task_id, signature) == receipt
    return receipt


def configure(c, *, attest=True, **updates):
    c.review_key = Ed25519PrivateKey.generate()
    scope = StandingDevelopment(
        sponsor_id=c.operator.actor_id,
        reviewer_public_key=c.review_key.public_key().public_bytes_raw().hex(),
        runtime_actor_id=c.worker.actor_id,
        base_sha=c.policy.base_sha,
        repository_id=c.policy.repository_id,
        repository_policy_digest=c.policy.repository_policy_digest,
        runtime_grants=RuntimeGrantLimits(lifetime_seconds=120, maximum_renewals=10),
        source_validation=SourceValidationLimits(
            allowed_paths=(DOC,),
            allowed_gates=("repository_integrity",),
            validation_policy_sha256="c" * 64,
            lifetime_seconds=600,
        ),
        coding_profiles=("8" * 64,),
        native_commit_lifetime_seconds=600,
        draft_publication=OperatingDraftLimits(
            repository_id=1234,
            base_branch="main",
            branch_prefix="codex/jarvis-",
            publisher_policy_sha256="6" * 64,
            lifetime_seconds=300,
        ),
    )
    scope = StandingDevelopment.model_validate(scope.model_dump() | updates)
    c.trust = VerifierTrust.model_validate(c.trust.model_dump() | {"standing": scope})
    c.app.state.settings.operating_verifier_trust_json = c.trust.model_dump_json()
    c.authorization.runtime_installation = (c.trust, lambda: None)
    if attest:
        attest_review(c)
    return scope


def reserve(c, request, approval):
    signed = signed_readback(c, approval)
    auth = c.authorization
    receipt = auth.accept_standing_readback(c.worker, signed)
    assert auth.accept_standing_readback(c.worker, signed) == receipt
    work = reservation_request(c, approval, receipt.receipt_id)
    intent = RuntimeGrantIntent.model_validate(work.model_dump(exclude={"runtime_grant_id"}))
    grants = c.app.state.operating_runtime_grants
    plan = grants.preview(c.worker, intent)
    grant = grants.issue(
        c.worker,
        RuntimeGrantRequest(**intent.model_dump(), expected_grant_plan_sha256=plan.plan_sha256),
    )
    assert "workspace.develop" in grant.record.plan.uses
    work = work.model_copy(update={"runtime_grant_id": grant.grant_id})
    result = c.service.reserve_under_policy(c.worker, work)
    assert result.plan.plan_hash == request.expected_plan_hash
    return work, grant, result


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_reservation_rechecks_executor_after_last_grant_challenge(candidate, monkeypatch):
    from app.autonomous_worker.provisioning import _find_permission
    from app.db.models import DevelopmentWorkspaceRow
    from app.identity import service as identities
    from app.models.identity import AssignPermissionRequest
    from app.operational_authorization import WORKSPACE_DECISION

    c = candidate
    intent = start(c)
    configure(c)
    approval = c.authorization.issue_standing(c.worker, intent)
    grants = c.app.state.operating_runtime_grants
    identity = c.app.state.identity_service
    permission = _find_permission(identity, "self_build.workspace")
    denial = identities.now() + timedelta(minutes=2)
    identity.assign_permission(
        c.worker.actor_id,
        AssignPermissionRequest(
            permission_id=permission.id,
            effect="deny",
            resource_type="task",
            resource_id=c.policy.task_id,
            starts_at=denial,
        ),
    )
    require = grants.require
    challenged = []

    def crossing(session, *args):
        result = require(session, *args)
        if session.scalar(
            select(AuditEventRow.id).where(AuditEventRow.event_type == WORKSPACE_DECISION)
        ):
            challenged.append(True)
            monkeypatch.setattr(identities, "now", lambda: denial)
        return result

    monkeypatch.setattr(grants, "require", crossing)
    with pytest.raises(DomainError) as error:
        reserve(c, intent, approval)
    assert error.value.code == "SELF_BUILD_PERMISSION_DENIED" and challenged == [True]
    with c.app.state.repository.session_factory() as session:
        assert (
            session.scalar(
                select(DevelopmentWorkspaceRow).where(
                    DevelopmentWorkspaceRow.task_id == c.policy.task_id
                )
            )
            is None
        )
        for model in (AuditEventRow, OutboxEventRow):
            assert (
                session.scalar(select(model).where(model.event_type == WORKSPACE_DECISION)) is None
            )


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_standing_child_derives_finite_authority_and_reuses_grant_and_outbox(candidate):
    c = candidate
    intent = start(c)
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.worker, intent)
    scope = configure(c)
    with TestClient(c.app) as client:
        response = client.post(
            "/api/operating-runtime/standing",
            headers={"X-Jarvis-Actor-Id": c.worker.actor_id},
            json=intent.model_dump(mode="json"),
        )
        assert response.status_code == 200, response.text
    approval = c.authorization.issue_standing(c.worker, intent)
    assert response.json()["data"]["policy_id"] == approval.policy_id
    assert approval.approved_by == c.operator.actor_id
    assert approval.policy.standing_evidence_sha256
    assert approval.policy.source_validation == scope.source_validation
    assert approval.policy.expires_at <= approval.approved_at + timedelta(hours=1)
    assert approval.policy.verifier_trust_sha256 == digest(c.trust.model_dump(mode="json"))
    with pytest.raises(DomainError):
        c.authorization.approve(c.operator, policy_request(approval.policy))
    with c.app.state.repository.session_factory() as session:
        event = session.get(AuditEventRow, approval.policy_id)
        assert event.actor == DECISION_ISSUER
        assert event.event_type == POLICY_APPROVED
        assert (
            session.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.event_type == POLICY_APPROVED)
            )
            == 1
        )
    signed = signed_readback(c, approval)
    with pytest.raises(DomainError):
        c.authorization.accept_standing_readback(
            c.worker, signed.model_copy(update={"signature": "0" * 128})
        )
    with pytest.raises(DomainError):
        c.authorization.accept_standing_readback(c.operator, signed)
    work, _, _ = reserve(c, intent, approval)
    c.authorization.revoke(
        c.operator,
        approval.policy_id,
        RevokeOperatingPolicy(expected_policy_sha256=approval.policy_sha256),
    )
    with pytest.raises(DomainError):
        c.service.reserve_under_policy(c.worker, work)
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.worker, intent)


def test_standing_cannot_adopt_an_unreviewed_arbitrary_task(candidate):
    c = candidate
    intent = start(c)
    configure(c, attest=False)
    with pytest.raises(DomainError, match=".*") as error:
        c.authorization.issue_standing(c.worker, intent)
    assert error.value.code == "STANDING_REVIEW_REQUIRED"


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_scope_is_pinned_by_trust_and_can_be_withdrawn_immediately(candidate):
    c = candidate
    intent = start(c)
    scope = configure(c)
    for changed in (
        {"base_sha": "b" * 40},
        {"expected_plan_hash": "4" * 64},
        {"worker_id": "wrong"},
        {"lease_token": "wrong"},
    ):
        with pytest.raises(DomainError):
            c.authorization.issue_standing(c.worker, intent.model_copy(update=changed))
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.operator, intent)
    approval = c.authorization.issue_standing(c.worker, intent)
    with c.app.state.task_leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.worker, intent)
    with c.app.state.task_leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = False
    c.app.state.settings.operating_verifier_trust_json = c.trust.model_dump_json(
        exclude={"standing"}
    )
    with pytest.raises(DomainError):
        c.authorization.accept_standing_readback(c.worker, signed_readback(c, approval))
    for path in ("apps/api/app/routine_changes.py", "docs/operating-release-acceptance.md"):
        with pytest.raises(ValidationError):
            configure(
                c,
                source_validation=scope.source_validation.model_dump() | {"allowed_paths": (path,)},
            )
    with pytest.raises(ValidationError):
        configure(c, sponsor_id=c.worker.actor_id)
    with pytest.raises(ValidationError):
        configure(c, sponsor_id=c.trust.verifier_id)


@pytest.mark.asyncio
@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("native", [False, True], ids=["provider", "native"])
@pytest.mark.parametrize("boundary", ["cancel_during_lease", "finish_during_grant"])
async def test_poll_drains_blocked_monitor_before_return(candidate, monkeypatch, native, boundary):
    import asyncio
    import threading
    from types import SimpleNamespace

    from app.db.models import TaskLeaseRow
    from app.development_agent import native_queue, standing_worker
    from app.development_agent.execution import DevelopmentExecutor
    from app.models.operational_authorization import UseRuntimeGrant
    from app.operating_development import GrantMonitor
    from app.operating_runtime_grants import GRANT_EVENT

    c = candidate
    intent = start(c)
    configure(c)
    approved = c.authorization.issue_standing(c.worker, intent)
    work, grant, _ = reserve(c, intent, approved)
    use = UseRuntimeGrant(**work.model_dump(exclude={"runtime_grant_id"}), grant_id=grant.grant_id)
    monitor = GrantMonitor(c.app, c.worker, use)
    grants = monitor.service
    task_id = grant.record.plan.task_id

    def ledger():
        with grants.leases.session_factory() as session:
            return session.get(TaskLeaseRow, task_id).version, session.scalar(
                select(func.count())
                .select_from(AuditEventRow)
                .where(AuditEventRow.task_id == task_id, AuditEventRow.event_type == GRANT_EVENT)
            )

    initial_version, initial_grants = ledger()
    assert initial_grants == 1
    cancellation = boundary == "cancel_during_lease"
    loop = asyncio.get_running_loop()
    entered, finished = asyncio.Event(), asyncio.Event()
    resume, native_done = threading.Event(), threading.Event()
    provider_done = asyncio.Event()

    def block():
        loop.call_soon_threadsafe(entered.set)
        assert resume.wait(20)

    # Block inside the real transaction after verification. The lease and the
    # grant are separate writes. A previously committed lease must be preserved.
    if cancellation:
        require = grants.require

        def checked(*args):
            result = require(*args)
            block()
            return result

        monkeypatch.setattr(grants, "require", checked)
    else:
        emit = c.authorization.emit

        def recording(*args, **kwargs):
            result = emit(*args, **kwargs)
            if args[1] == GRANT_EVENT:
                block()
            return result

        monkeypatch.setattr(c.authorization, "emit", recording)

    renewal = monitor.renew

    def tracked():
        try:
            renewal()
        finally:
            loop.call_soon_threadsafe(finished.set)

    monkeypatch.setattr(monitor, "renew", tracked)
    monkeypatch.setattr(monitor, "renewal_delay", lambda: 0)
    monkeypatch.setattr(standing_worker, "active_monitor", lambda *args: monitor)

    async def provider(**kwargs):
        await provider_done.wait()
        return "completed"

    def advance(*args):
        assert native_done.wait(20)
        return "completed"

    monkeypatch.setattr(native_queue, "advance_queued", advance)
    owner = DevelopmentExecutor(
        c.app, SimpleNamespace(timeout_seconds=60), SimpleNamespace(execute=provider)
    )
    owner.monitor_interval_seconds = 0.01
    monkeypatch.setattr(owner, "route", lambda root: None)
    monkeypatch.setattr(owner, "check", lambda *args: None)
    monkeypatch.setattr(owner.dispatches, "remaining_seconds", lambda root: 60)
    if native:
        operation = owner.native_call(c.worker, "workspace", use, "dispatch")
    else:
        request = SimpleNamespace(
            timeout_seconds=60, model_copy=lambda **kw: SimpleNamespace(max_output_tokens=16)
        )
        record = SimpleNamespace(
            reservation=SimpleNamespace(request=request, dispatch_id="dispatch")
        )
        operation = owner.call(c.worker, "workspace", use, record, object())
    task = asyncio.create_task(operation)
    try:
        await asyncio.wait_for(entered.wait(), 15)
        if cancellation:
            task.cancel()
        provider_done.set()
        native_done.set()
        await asyncio.wait({task}, timeout=0.2)
        draining = not task.done()
        if cancellation:
            task.cancel()
            await asyncio.sleep(0)
    finally:
        resume.set()
        native_done.set()
        provider_done.set()
    if cancellation:
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        assert await task == "completed"
    settled_at_return = finished.is_set()
    await asyncio.wait_for(finished.wait(), 10)
    assert ledger() == (initial_version + int(not cancellation), initial_grants)
    assert monitor.current == use and draining and settled_at_return


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize(
    "boundary", ["after_fence", "queue_changed", "cancel_at_commit", "expire_at_commit", "valid"]
)
def test_native_attempt_rechecks_queue_and_progress_in_writer(candidate, monkeypatch, boundary):
    from contextvars import ContextVar
    from threading import Event
    from types import SimpleNamespace

    from app.development_agent import native_queue

    c = candidate
    leases = c.app.state.task_leases
    stopped = Event()
    expired = False
    value = SimpleNamespace(
        workspace_id="workspace",
        task_id=c.policy.task_id,
        dispatch_id="dispatch",
        queue_id="q",
        kind="publication" if boundary.endswith("commit") else "commit",
    )
    root = SimpleNamespace(plan=SimpleNamespace(limits=SimpleNamespace(queued_for_worker=True)))

    def remaining(current):
        assert current is root
        if expired:
            raise DomainError("DEVELOPMENT_BUDGET_EXHAUSTED", "Expired", 409)
        return 30

    def checked(*args, **kwargs):
        if boundary == "after_fence":
            stopped.set()
        return root, SimpleNamespace(editing_binding=object(), response=object())

    def selection(*args, **kwargs):
        return None if boundary == "queue_changed" else value

    def emit(session, row, actor, kind, data):
        nonlocal expired
        leases._add_event(session, kind, "Native attempt", task_id=value.task_id, payload=data)
        if boundary == "cancel_at_commit":
            stopped.set()
        if boundary == "expire_at_commit":
            expired = True

    monkeypatch.setattr(native_queue, "_validated_selection", selection)
    creation = SimpleNamespace(fence=lambda *args: (object(),), git=SimpleNamespace(event=emit))
    service = SimpleNamespace(
        settings=SimpleNamespace(worker_enabled=True),
        enabled=lambda: None,
        _native_stop=ContextVar("attempt_stop", default=stopped),
        dispatches=SimpleNamespace(
            creation=creation,
            repository=SimpleNamespace(leases=leases),
            check_in_session=checked,
            remaining_seconds=remaining,
        ),
    )

    def attempt():
        native_queue.reserve_attempt(service, c.worker, c.reservation, value)

    if boundary == "valid":
        attempt()
    else:
        with pytest.raises(DomainError) as refused:
            attempt()
        assert (
            refused.value.code
            == {
                "cancel_at_commit": "DEVELOPMENT_AUTHORITY_LOST",
                "after_fence": "DEVELOPMENT_AUTHORITY_LOST",
                "expire_at_commit": "DEVELOPMENT_BUDGET_EXHAUSTED",
                "queue_changed": "DEVELOPMENT_NATIVE_QUEUE_CHANGED",
            }[boundary]
        )
    with leases.session_factory() as session:
        for model in (AuditEventRow, OutboxEventRow):
            assert session.scalar(
                select(func.count())
                .select_from(model)
                .where(model.event_type == native_queue.ATTEMPT)
            ) == int(boundary == "valid")


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_grant_monitor_renews_only_live_exact_authority(candidate):
    from app.models.operational_authorization import UseRuntimeGrant
    from app.operating_development import GrantMonitor

    c = candidate
    intent = start(c)
    configure(c)
    approved = c.authorization.issue_standing(c.worker, intent)
    work, grant, _ = reserve(c, intent, approved)
    original = UseRuntimeGrant(
        **work.model_dump(exclude={"runtime_grant_id"}), grant_id=grant.grant_id
    )
    monitor = GrantMonitor(c.app, c.worker, original)
    assert monitor.current == original
    assert monitor.remaining() > 0
    monitor.renew()
    assert monitor.current.grant_id != grant.grant_id
    assert monitor.current.model_dump(exclude={"grant_id"}) == original.model_dump(
        exclude={"grant_id"}
    )
    with pytest.raises(DomainError):
        GrantMonitor(c.app, c.worker, original)
    c.authorization.revoke(
        c.operator,
        approved.policy_id,
        RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
    )
    with pytest.raises(DomainError):
        monitor.renew()


@pytest.mark.asyncio
async def test_standing_coder_preflight_uses_exact_live_hosted_role(capacity):
    from types import SimpleNamespace

    from app.development_agent.standing_start import _require_coder, qualified_coder
    from tests.test_hosted_development import (
        CAPABILITIES,
        allowance,
        application_settings,
        configuration,
        planning_router,
    )

    grant = allowance(capabilities=CAPABILITIES)
    router = planning_router(capacity, grant)
    provider = router.registry.get("groq")
    provider.configuration_guard = lambda: True
    pin = "d" * 64
    scope = SimpleNamespace(remote_coding_bindings=(pin,))
    selected = grant, SimpleNamespace(model="model"), pin

    class Standing:
        grants = {"groq": grant}

        def role_binding(self, name, role):
            assert (name, role) == ("groq", "coding")
            return selected

        def role_route(self, name, role):
            assert (name, role) == ("groq", "coding")
            return provider

    config = configuration(worker_enabled=True)
    state = SimpleNamespace(
        settings=application_settings(grant),
        development_provider_settings=config,
        model_router=router,
        standing_routes=Standing(),
    )
    worker = SimpleNamespace(app=SimpleNamespace(state=state), settings=config)
    limits = await qualified_coder(worker, scope)
    assert limits.coding_qualification_sha256 == pin
    assert limits.hosted_route_digest and limits.local_endpoint is None
    assert (limits.provider, limits.model) == ("groq", "model")
    _require_coder(worker, scope, limits)
    selected = grant, SimpleNamespace(model="model"), "e" * 64
    with pytest.raises(DomainError):
        _require_coder(worker, scope, limits)
    assert await qualified_coder(worker, scope) is None
    selected = grant, SimpleNamespace(model="other"), pin
    assert await qualified_coder(worker, scope) is None
    selected = grant, SimpleNamespace(model="model"), pin
    provider.configuration_guard = lambda: False
    assert await qualified_coder(worker, scope) is None


async def cancel_during_check(operation, install):
    """Cancel a real poll after a positive blocking check, before it returns."""
    import asyncio
    import threading

    loop = asyncio.get_running_loop()
    entered = asyncio.Event()
    resume = threading.Event()
    finished = threading.Event()

    def block():
        loop.call_soon_threadsafe(entered.set)
        assert resume.wait(20)
        finished.set()

    install(block)
    task = asyncio.create_task(operation())
    try:
        await asyncio.wait_for(entered.wait(), 60)
        task.cancel()
        await asyncio.sleep(0)
        draining = not task.done()
    finally:
        resume.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert draining and finished.is_set()


@pytest.mark.asyncio
async def test_cancelling_grant_monitor_stops_only_its_native_effects():
    import asyncio
    import threading

    from app.development_agent.native_queue import _require_not_cancelled
    from app.operating_development import GrantMonitor

    monitor = object.__new__(GrantMonitor)
    monitor.renewal_delay = lambda: 60
    started, resume = asyncio.Event(), threading.Event()
    loop = asyncio.get_running_loop()
    refused = []

    def operation():
        _require_not_cancelled(None)
        loop.call_soon_threadsafe(started.set)
        assert resume.wait(10)
        try:
            _require_not_cancelled(None)
        except DomainError as error:
            refused.append(error.code)

    task = asyncio.create_task(monitor.run(operation))
    try:
        await asyncio.wait_for(started.wait(), 10)
        task.cancel()
        await asyncio.sleep(0)
        assert not task.done()
        _require_not_cancelled(None)
    finally:
        resume.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert refused == ["DEVELOPMENT_AUTHORITY_LOST"]
    await asyncio.to_thread(_require_not_cancelled, None)


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_standing_review_validates_analysis_once_per_challenge(candidate, monkeypatch):
    from app.operating_standing import review_message
    from app.self_improvement.backlog_repository import ImprovementBacklogRepository as Backlog

    c = candidate
    start(c)
    configure(c, attest=False)
    validate = Backlog.validate_lineage
    checks = []

    def measured(session, entry):
        checks.append(entry.baseline_id)
        return validate(session, entry)

    with c.app.state.repository.session_factory() as session:
        original = review_message(c.authorization, session, c.policy.task_id, c.trust)
        monkeypatch.setattr(Backlog, "validate_lineage", staticmethod(measured))
        for number in (1, 2):
            assert review_message(c.authorization, session, c.policy.task_id, c.trust) == original
            assert len(checks) == number


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("delay", ["writer", "authorization"])
def test_lease_cannot_be_renewed_after_expiry(candidate, monkeypatch, delay):
    from contextlib import contextmanager

    from app.db.models import TaskLeaseRow
    from app.repositories import task_leases

    leases = candidate.app.state.task_leases
    task_id = candidate.policy.task_id
    with leases.session_factory() as session:
        lease = session.get(TaskLeaseRow, task_id)
        expiry = task_leases._utc(lease.expires_at)
        worker_id, token, version = lease.worker_id, lease.lease_token, lease.version

    current = expiry - timedelta(seconds=1)
    write = leases._write

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return current.astimezone(tz)

    @contextmanager
    def delayed_writer():
        nonlocal current
        with write() as session:
            if delay == "writer":
                current = expiry
            yield session

    def authorize(session):
        nonlocal current
        assert session.in_transaction()
        current = expiry

    monkeypatch.setattr(task_leases, "datetime", Clock)
    monkeypatch.setattr(leases, "_write", delayed_writer)
    guard = authorize if delay == "authorization" else None
    with pytest.raises(DomainError) as refused:
        leases.renew_lease(task_id, worker_id, token, commit_guard=guard)
    assert refused.value.code == "TASK_LEASE_LOST"
    with leases.session_factory() as session:
        lease = session.get(TaskLeaseRow, task_id)
        assert lease.version == version and task_leases._utc(lease.expires_at) == expiry


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_renewal_only_retries_busy_begin_before_the_live_authority_fence(candidate, monkeypatch):
    import sqlite3

    from sqlalchemy.exc import OperationalError

    from app.models.operational_authorization import UseRuntimeGrant
    from app.operating_development import GrantMonitor

    c = candidate
    intent = start(c)
    configure(c)
    approved = c.authorization.issue_standing(c.worker, intent)
    work, grant, _ = reserve(c, intent, approved)
    original = UseRuntimeGrant(
        **work.model_dump(exclude={"runtime_grant_id"}), grant_id=grant.grant_id
    )
    monitor = GrantMonitor(c.app, c.worker, original)
    leases = monitor.service.leases
    renew = leases.renew_lease
    attempts = []
    monkeypatch.setattr("app.operating_development.sleep", lambda delay: None)

    def busy(*args, commit_guard):
        attempts.append(digest(args))
        if mode == "transient" and len(attempts) == 2:
            return renew(*args, commit_guard=commit_guard)
        if mode == "after_fence":
            with leases.session_factory() as session:
                commit_guard(session)
        failure = sqlite3.OperationalError("simulated")
        failure.sqlite_errorcode = sqlite3.SQLITE_IOERR if mode == "io" else sqlite3.SQLITE_BUSY
        statement = "COMMIT" if mode == "commit" else "BEGIN IMMEDIATE"
        raise OperationalError(statement, (), failure)

    monkeypatch.setattr(leases, "renew_lease", busy)
    for mode in ("io", "commit", "after_fence", "persistent", "expiring"):
        attempts.clear()
        with monkeypatch.context() as context:
            if mode == "expiring":
                context.setattr(monitor, "remaining", lambda: 0.1)
            with pytest.raises(OperationalError):
                monitor.renew()
        assert len(attempts) == (20 if mode == "persistent" else 1)
        assert monitor.current == original
    mode = "transient"
    attempts.clear()
    # The lease can renew successfully and a native writer can immediately
    # reacquire SQLite before the independent grant transaction starts.
    from contextlib import contextmanager

    write = leases._write
    issue = monitor.service.issue
    acquisitions = []

    @contextmanager
    def contended():
        acquisitions.append(True)
        if len(acquisitions) == 1:
            failure = sqlite3.OperationalError("grant writer busy")
            failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise OperationalError("BEGIN IMMEDIATE", (), failure)
        with write() as session:
            yield session

    def issue_with_contention(*args, **kwargs):
        with monkeypatch.context() as patch:
            patch.setattr(leases, "_write", contended)
            return issue(*args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(monitor.service, "issue", issue_with_contention)
        monitor.renew()
    assert len(acquisitions) == 2
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    assert monitor.grant.record.renewal_number == grant.record.renewal_number + 1

    def revoke(delay):
        c.authorization.revoke(
            c.operator,
            approved.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=approved.policy_sha256),
        )

    monkeypatch.setattr("app.operating_development.sleep", revoke)
    attempts.clear()
    with pytest.raises(DomainError):
        monitor.renew()
    assert len(attempts) == 2
    assert monitor.grant.record.renewal_number == grant.record.renewal_number + 1


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("boundary", ["busy", "emit"])
def test_cancelled_grant_renewal_never_advances_the_grant(candidate, monkeypatch, boundary):
    import sqlite3
    from contextlib import contextmanager
    from threading import Event

    from sqlalchemy.exc import OperationalError

    from app.models.operational_authorization import UseRuntimeGrant
    from app.operating_cancellation import _stops
    from app.operating_development import GrantMonitor

    c = candidate
    intent = start(c)
    configure(c)
    approved = c.authorization.issue_standing(c.worker, intent)
    work, grant, _ = reserve(c, intent, approved)
    original = UseRuntimeGrant(
        **work.model_dump(exclude={"runtime_grant_id"}), grant_id=grant.grant_id
    )
    monitor = GrantMonitor(c.app, c.worker, original)
    leases = monitor.service.leases
    write, emit = leases._write, c.authorization.emit
    stopped, acquisitions = Event(), []

    @contextmanager
    def writer():
        acquisitions.append(True)
        if boundary == "busy" and len(acquisitions) == 2:
            failure = sqlite3.OperationalError("grant writer busy")
            failure.sqlite_errorcode = sqlite3.SQLITE_BUSY
            raise OperationalError("BEGIN IMMEDIATE", (), failure)
        with write() as session:
            yield session

    def interrupt(*args, **kwargs):
        result = emit(*args, **kwargs)
        stopped.set()
        return result

    token = _stops.set((stopped,))
    try:
        with monkeypatch.context() as patch:
            patch.setattr(leases, "_write", writer)
            patch.setattr("app.operating_development.sleep", lambda _: stopped.set())
            patch.setattr(c.authorization, "emit", interrupt)
            with pytest.raises(DomainError) as failure:
                monitor.renew()
            assert failure.value.code == "DEVELOPMENT_AUTHORITY_LOST"
            assert len(acquisitions) == 2
    finally:
        _stops.reset(token)
    assert monitor.current == original
    assert GrantMonitor(c.app, c.worker, original).grant == grant


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_standing_rechecks_independent_planner_review_at_issue_and_use(candidate, monkeypatch):
    from app.db.models import IdentityAgentRow, ModelExecutionRow, ResultReviewRow

    c = candidate
    intent = start(c)
    configure(c)
    approval = c.authorization.issue_standing(c.worker, intent)
    with c.app.state.task_leases._write() as session:
        review = session.scalar(select(ResultReviewRow))
        execution = session.get(ModelExecutionRow, review.execution_id)
        reviewer = session.get(IdentityAgentRow, review.actor_id)
        # The lineage join already checked these rows. Reuse only within this check.
        get = session.get

        def checked_get(model, *args, **kwargs):
            assert model not in (ResultReviewRow, ModelExecutionRow)
            return get(model, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(session, "get", checked_get)
            c.authorization.current(session, approval.policy_id, datetime.now(UTC))
        reviewer.is_enabled = False
        with pytest.raises(DomainError):
            c.authorization.current(session, approval.policy_id, datetime.now(UTC))
        reviewer.is_enabled = True
        execution.target_agent_id = review.actor_id
    with pytest.raises(DomainError):
        c.authorization.issue_standing(c.worker, intent)


@pytest.mark.parametrize("hybrid", [False, True])
def test_reviewed_child_start_requires_explicit_scope_and_keeps_original_attempt(
    candidate, tmp_path, monkeypatch, hybrid
):
    import asyncio

    from app.autonomous_worker.provisioning import _find_permission, configure_task_actor
    from app.db.models import AgentRuntimeRunRow, TaskLeaseRow
    from app.development_agent.standing_start import start_reviewed_child
    from app.models.identity import AssignPermissionRequest
    from app.models.improvement_schedule import ImprovementSchedulePolicy
    from tests.test_automatic_installation import machine
    from tests.test_development_execution import local_worker
    from tests.test_improvement_schedule import accepted_scheduled_development

    c = candidate
    state = c.app.state
    receipt = asyncio.run(
        accepted_scheduled_development(c.app, tmp_path, "Document the value accessor.")
    )
    task_id = receipt.developmentTaskId
    assert configure_task_actor(c.app, task_id, c.worker.stable_key) == c.worker.actor_id
    worker = local_worker(c.app, None)
    state.development_executor = worker
    owner = state.task_leases.register_worker("standing", "standing", 60)
    machine(c, attest=False)
    from app.model_providers.ollama import OllamaProvider
    from tests.test_development_execution import fixture_coding_profile

    pin = asyncio.run(fixture_coding_profile(c.app, tmp_path / "worktrees" / "code", "c" * 64))
    scope = c.trust.standing.model_copy(
        update={"coding_profiles": (pin,), "remote_coding_bindings": ("d" * 64,)}
    )
    c.trust = c.trust.model_copy(update={"standing": scope})
    state.settings.operating_verifier_trust_json = c.trust.model_dump_json()
    c.authorization.runtime_installation = (c.trust, lambda: None)
    manifest = "c" * 64

    async def installed_catalog(provider):
        return {"models": [{"name": "coding-model", "digest": manifest}]}

    monkeypatch.setattr(OllamaProvider, "_model_catalog", installed_catalog)
    settings = state.settings
    settings.autonomous_worker_actor_id = c.worker.actor_id
    settings.autonomous_worker_enabled = True
    settings.model_execution_mode = "local_only"
    if hybrid:
        from tests.test_free_ai_capacity import allowance

        settings.model_free_allowances_json = f"[{allowance().model_dump_json()}]"
        settings.model_execution_mode = "free_only"
        settings.model_verified_cloud_enabled = True
    settings.improvement_schedule_json = ImprovementSchedulePolicy(
        enabled=True,
        actor_id=c.worker.actor_id,
        repo_sha=c.policy.base_sha,
        configuration_fingerprint="a" * 64,
        safety_fingerprint="b" * 64,
        auto_admit=True,
        queue_planning=True,
    ).model_dump_json()

    def run():
        selected = asyncio.run(start_reviewed_child(worker, c.worker, owner.id, c.trust))
        with state.repository.session_factory() as session:
            rows = session.scalars(
                select(AgentRuntimeRunRow).where(AgentRuntimeRunRow.task_id == task_id)
            ).all()
            lease = session.get(TaskLeaseRow, task_id)
            if not rows:
                assert lease is None
                return None
            assert len(rows) == 1 and rows[0].state == "running" and rows[0].attempt_count == 1
            assert selected == rows[0].run_id
            assert lease is not None and lease.worker_id == owner.id and lease.attempt_number == 1
            return rows[0].run_id, rows[0].active_attempt_id, lease.attempt_number

    assert run() is None
    identity = state.identity_service
    for actor, key, target in (
        (c.worker, "results.read", receipt.taskId),
        (c.worker, "self_build.workspace", task_id),
        (c.operator, "runtime.read", task_id),
        (c.operator, "runtime.execute", task_id),
        (c.operator, "self_build.workspace", task_id),
    ):
        permission = _find_permission(identity, key)
        identity.assign_permission(
            actor.actor_id,
            AssignPermissionRequest(
                permission_id=permission.id,
                effect="allow",
                resource_type="task",
                resource_id=target,
            ),
        )
    assert run() is None
    attest_review(c, task_id)
    from types import SimpleNamespace

    from app.db.models import DevelopmentWorkspaceRow, TaskAttemptRow
    from app.development_agent.standing_worker import admit_owned

    def unavailable():
        asyncio.run(admit_owned(worker, c.worker, owner.id))
        with state.repository.session_factory() as session:
            for model in (
                AgentRuntimeRunRow,
                TaskAttemptRow,
                TaskLeaseRow,
                DevelopmentWorkspaceRow,
            ):
                assert session.scalar(select(model).where(model.task_id == task_id)) is None
            assert (
                session.scalar(
                    select(AuditEventRow.id).where(
                        AuditEventRow.task_id == task_id,
                        AuditEventRow.event_type == POLICY_APPROVED,
                    )
                )
                is None
            )

    if hybrid:
        with monkeypatch.context() as mismatch:
            mismatch.setattr(worker.settings, "provider", "verified")
            mismatch.setattr(worker.settings, "hosted_provider", "groq")
            mismatch.setattr(
                state,
                "standing_routes",
                SimpleNamespace(role_binding=lambda name, role: (None, None, "e" * 64)),
            )
            unavailable()
    with monkeypatch.context() as mismatch:
        mismatch.setattr(worker.settings, "coding_profile_pool", ("e" * 64,))
        unavailable()
    manifest = "e" * 64
    unavailable()
    manifest = "c" * 64

    if hybrid:
        settings.model_verified_cloud_enabled = False
        assert run() is None
        settings.model_verified_cloud_enabled = True
        worker.settings.provider = "verified"
        assert run() is None
        worker.settings.provider = "local"
    with state.task_leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = True
    with monkeypatch.context() as stopped:

        async def unexpected_catalog(*args):
            pytest.fail("a stopped worker must not poll the model registry")

        stopped.setattr(OllamaProvider, "_model_catalog", unexpected_catalog)
        assert run() is None
    with state.task_leases._write() as session:
        session.get(SystemStateRow, 1).emergency_stop = False
    if not hybrid:
        from app.development_agent import standing_start

        def install(block):
            check = standing_start._lineage

            def delayed(*args):
                result = check(*args)
                block()
                return result

            interrupted.setattr(standing_start, "_lineage", delayed)

        with monkeypatch.context() as interrupted:
            asyncio.run(
                cancel_during_check(
                    lambda: start_reviewed_child(worker, c.worker, owner.id, c.trust), install
                )
            )
        with state.repository.session_factory() as session:
            assert (
                session.scalar(
                    select(AgentRuntimeRunRow).where(AgentRuntimeRunRow.task_id == task_id)
                )
                is None
            )
            assert session.get(TaskLeaseRow, task_id) is None

    original = state.task_leases.acquire_task

    def revoke_before_claim(*args, **kwargs):
        settings.operating_verifier_trust_json = None
        return original(*args, **kwargs)

    with monkeypatch.context() as setup:
        setup.setattr(state.task_leases, "acquire_task", revoke_before_claim)
        assert asyncio.run(start_reviewed_child(worker, c.worker, owner.id, c.trust)) is None
    with state.repository.session_factory() as session:
        pending = session.scalar(
            select(AgentRuntimeRunRow).where(AgentRuntimeRunRow.task_id == task_id)
        )
        assert pending.state == "queued" and session.get(TaskLeaseRow, task_id) is None
        run_id = pending.run_id
    settings.operating_verifier_trust_json = c.trust.model_dump_json()
    # A positive final installation reply cannot keep a review permission or
    # qualified coding profile current while the first lease is being acquired.
    from app.db.models import IdentityAgentRow
    from app.identity import service as identities
    from app.model_qualification import scheduled_routing

    denied_at = identities.now() + timedelta(minutes=10)
    with state.repository.session_factory() as session:
        reviewer_id = session.scalar(
            select(IdentityAgentRow.id).where(
                IdentityAgentRow.stable_key == "local-result-reviewer"
            )
        )
    assert reviewer_id is not None
    if hybrid:
        identity.assign_permission(
            reviewer_id,
            AssignPermissionRequest(
                permission_id=_find_permission(identity, "results.review").id,
                effect="deny",
                resource_type="task",
                resource_id=receipt.taskId,
                starts_at=denied_at,
            ),
        )

    class ExpiredProfile(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime.now(tz) + scheduled_routing.PROFILE_MAX_AGE + timedelta(days=1)

    replies = []
    sponsor = c.authorization.standing_sponsor

    def slow_sponsor(*args):
        result = sponsor(*args)
        replies.append(True)
        if len(replies) == 2:
            if hybrid:
                challenge.setattr(identities, "now", lambda: denied_at)
            else:
                challenge.setattr(scheduled_routing, "datetime", ExpiredProfile)
        return result

    def contested_claim(*args, **kwargs):
        challenge.setattr(c.authorization, "standing_sponsor", slow_sponsor)
        return original(*args, **kwargs)

    with monkeypatch.context() as challenge:
        challenge.setattr(state.task_leases, "acquire_task", contested_claim)
        assert asyncio.run(start_reviewed_child(worker, c.worker, owner.id, c.trust)) is None
        assert len(replies) >= 2
    with state.repository.session_factory() as session:
        pending = session.get(AgentRuntimeRunRow, run_id)
        assert pending.state == "queued" and pending.attempt_count == 0
        assert session.get(TaskLeaseRow, task_id) is None
        assert not session.scalar(
            select(TaskAttemptRow.id).where(TaskAttemptRow.task_id == task_id)
        )

    # A positive lineage challenge can return after the original lease expires.
    # Keep the runtime queued until a current guard can commit the first claim.
    from app.development_agent import standing_start

    lineage = standing_start._lineage
    after = []

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return after[-1] if after else datetime.now(tz)

    def slow_lineage(session, *args):
        proof = lineage(session, *args)
        lease = session.get(TaskLeaseRow, task_id)
        if lease is not None:
            after.append(lease.expires_at.replace(tzinfo=UTC))
        return proof

    with monkeypatch.context() as delayed:
        delayed.setattr(standing_start, "datetime", Clock)
        delayed.setattr(standing_start, "_lineage", slow_lineage)
        assert asyncio.run(start_reviewed_child(worker, c.worker, owner.id, c.trust)) is None
        assert after
        with state.repository.session_factory() as session:
            queued = session.get(AgentRuntimeRunRow, run_id)
            assert queued.state == "queued" and queued.attempt_count == 0
            assert session.get(TaskLeaseRow, task_id).attempt_number == 1
    first = run()
    assert first is not None and first[0] == run_id
    assert run() == first
    if not hybrid:
        # Cancellation while the reservation policy is still being recorded
        # must roll back the new decision and its outbox item in this poll.
        def interrupt_issuance(block):
            emit = c.authorization.emit

            def delayed(session, kind, *args, **kwargs):
                event_id = emit(session, kind, *args, **kwargs)
                if kind == POLICY_APPROVED:
                    block()
                return event_id

            interrupted.setattr(c.authorization, "emit", delayed)

        with monkeypatch.context() as interrupted:
            asyncio.run(
                cancel_during_check(
                    lambda: admit_owned(worker, c.worker, owner.id), interrupt_issuance
                )
            )
        with state.repository.session_factory() as session:
            assert (
                session.scalar(
                    select(DevelopmentWorkspaceRow).where(
                        DevelopmentWorkspaceRow.task_id == task_id
                    )
                )
                is None
            )
            for model in (AuditEventRow, OutboxEventRow):
                assert (
                    session.scalar(select(model).where(model.event_type == POLICY_APPROVED)) is None
                )
    with state.task_leases._write() as session:
        session.get(TaskLeaseRow, task_id).expires_at = datetime.now(UTC) + timedelta(seconds=8)
    asyncio.run(admit_owned(worker, c.worker, owner.id))
    with state.repository.session_factory() as session:
        assert session.get(TaskLeaseRow, task_id).expires_at.replace(tzinfo=UTC) > datetime.now(
            UTC
        ) + timedelta(seconds=25)
        assert session.scalar(
            select(AuditEventRow.id).where(
                AuditEventRow.task_id == task_id, AuditEventRow.event_type == POLICY_APPROVED
            )
        )
    with state.task_leases._write() as session:
        session.get(TaskLeaseRow, task_id).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert asyncio.run(start_reviewed_child(worker, c.worker, owner.id, c.trust)) is None


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_spoofed_review_row_or_local_actor_header_cannot_approve_standing(candidate):
    from app.db.models import ResultReviewRow, TaskRow
    from app.operating_standing import REVIEW_ACCEPTED, accept_review, review_message

    c = candidate
    intent = start(c)
    configure(c, attest=False)
    auth, task_id = c.authorization, c.policy.task_id
    with c.app.state.repository.session_factory() as session:
        message = review_message(auth, session, task_id, c.trust)
        reviewer = session.scalar(select(ResultReviewRow.actor_id))
    with TestClient(c.app) as client:
        for actor_id in (reviewer, c.worker.actor_id):
            response = client.post(
                "/api/operating-runtime/standing",
                headers={"X-Jarvis-Actor-Id": actor_id},
                json=intent.model_dump(mode="json"),
            )
            assert response.status_code == 403
    with pytest.raises(ValidationError):
        VerifierTrust.model_validate(
            c.trust.model_dump() | {"public_key": c.trust.standing.reviewer_public_key}
        )
    with pytest.raises(DomainError) as missing:
        auth.issue_standing(c.worker, intent)
    assert missing.value.code == "STANDING_REVIEW_SIGNATURE_REQUIRED"
    for signature in ("", "0" * 128, c.key.sign(message).hex()):
        with pytest.raises(DomainError):
            accept_review(auth, task_id, signature)
    with c.app.state.repository.session_factory() as session:
        assert (
            session.scalar(
                select(AuditEventRow).where(
                    AuditEventRow.event_type.in_((REVIEW_ACCEPTED, POLICY_APPROVED))
                )
            )
            is None
        )
    with pytest.raises(DomainError):
        accept_review(auth, task_id, c.review_key.sign(message + b"changed").hex())
    receipt = attest_review(c)
    approval = auth.issue_standing(c.worker, intent)
    with c.app.state.task_leases._write() as session:
        assert session.get(AuditEventRow, receipt).actor == DECISION_ISSUER
        assert (
            session.scalar(
                select(func.count())
                .select_from(OutboxEventRow)
                .where(OutboxEventRow.event_type == REVIEW_ACCEPTED)
            )
            == 1
        )
        task = session.get(TaskRow, task_id)
        original = task.description
        task.description += " altered"
        with pytest.raises(DomainError) as changed:
            auth.current(session, approval.policy_id, datetime.now(UTC))
        assert changed.value.code == "STANDING_REVIEW_SIGNATURE_REQUIRED"
        task.description = original
        review = session.scalar(select(ResultReviewRow))
        review.reason += " altered"
        with pytest.raises(DomainError):
            auth.current(session, approval.policy_id, datetime.now(UTC))


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
@pytest.mark.parametrize("revoke", [False, True])
def test_standing_policy_never_reissued_after_event_rotation(candidate, revoke):
    c = candidate
    intent = start(c)
    configure(c)
    auth = c.authorization
    approval = auth.issue_standing(c.worker, intent)
    if revoke:
        auth.revoke(
            c.operator,
            approval.policy_id,
            RevokeOperatingPolicy(expected_policy_sha256=approval.policy_sha256),
        )
    with c.app.state.task_leases._write() as session:
        state = session.get(SystemStateRow, 1)
        state.event_session_id = "rotated-test-session"
        state.current_sequence_number = 0
    with pytest.raises(DomainError) as conflict:
        auth.issue_standing(c.worker, intent)
    assert conflict.value.code == "STANDING_POLICY_CONFLICT"
    with c.app.state.repository.session_factory() as session:
        assert (
            session.scalar(
                select(func.count())
                .select_from(AuditEventRow)
                .where(AuditEventRow.event_type == POLICY_APPROVED)
            )
            == 1
        )


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_withdrawing_live_installation_fences_existing_grant_mid_poll(candidate):
    from types import SimpleNamespace

    from app.autonomous_worker.__main__ import InstalledWorker, _install_worker
    from app.models.operational_authorization import UseRuntimeGrant
    from app.operating_development import GrantMonitor, OperatingDevelopment

    c = candidate
    intent = start(c)
    configure(c, draft_publication=None)
    valid = True

    def guard():
        if not valid:
            raise DomainError("BOUNDARY_WITHDRAWN", "Installation withdrawn.", 403)

    installation = InstalledWorker(SimpleNamespace(verify=lambda receipt: pytest.fail()), guard)
    _install_worker(c.app, installation)
    c.app.state.standing_worker_guard()
    approved = c.authorization.issue_standing(c.worker, intent)
    work, grant, reservation = reserve(c, intent, approved)
    use = UseRuntimeGrant(**work.model_dump(exclude={"runtime_grant_id"}), grant_id=grant.grant_id)
    monitor = GrantMonitor(c.app, c.worker, use)
    valid = False
    for effect in (
        monitor.renew,
        lambda: c.authorization.issue_standing(c.worker, intent),
        lambda: OperatingDevelopment(c.app).materialize(c.worker, reservation.workspace_id, use),
    ):
        with pytest.raises(DomainError) as error:
            effect()
        assert error.value.code == "BOUNDARY_WITHDRAWN"
    assert monitor.current == use


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_standing_routes_refuse_second_attempt_and_replaced_lease_before_first_grant(candidate):
    from app.db.models import AgentRuntimeAttemptRow, TaskAttemptRow, TaskLeaseRow, TaskRow

    c = candidate
    intent = start(c)
    configure(c)
    headers = {"X-Jarvis-Actor-Id": c.worker.actor_id}
    with TestClient(c.app) as client:

        def rejected():
            for suffix in ("standing", "standing/receipt"):
                response = client.post(
                    "/api/operating-runtime/" + suffix,
                    headers=headers,
                    json=intent.model_dump(mode="json"),
                )
                assert response.status_code == 403 and "STANDING_OWNER_REQUIRED" in response.text

        run = c.app.state.agent_runtime_service.read_run_authorized(intent.runtime_run_id, c.worker)
        for model, key, field, wrong, right in (
            (TaskRow, c.policy.task_id, "retry_count", 1, 0),
            (
                AgentRuntimeAttemptRow,
                (run.active_attempt_id, intent.runtime_run_id),
                "attempt_number",
                2,
                1,
            ),
            (TaskLeaseRow, c.policy.task_id, "attempt_number", 2, 1),
        ):
            with c.app.state.task_leases._write() as session:
                setattr(session.get(model, key), field, wrong)
            rejected()
            with c.app.state.task_leases._write() as session:
                setattr(session.get(model, key), field, right)

        approval = c.authorization.issue_standing(c.worker, intent)
        receipt = c.authorization.accept_standing_readback(c.worker, signed_readback(c, approval))
        work = reservation_request(c, approval, receipt.receipt_id)
        preview = RuntimeGrantIntent.model_validate(work.model_dump(exclude={"runtime_grant_id"}))
        plan = c.app.state.operating_runtime_grants.preview(c.worker, preview)
        with c.app.state.task_leases._write() as session:
            lease = session.get(TaskLeaseRow, c.policy.task_id)
            attempt = session.scalar(
                select(TaskAttemptRow).where(TaskAttemptRow.task_id == c.policy.task_id)
            )
            lease.lease_token = attempt.lease_token = "new-lease"
        replaced = preview.model_copy(update={"lease_token": "new-lease"})
        body = RuntimeGrantRequest(
            **replaced.model_dump(), expected_grant_plan_sha256=plan.plan_sha256
        )
        for suffix, payload in (("preview", replaced), ("grants", body)):
            response = client.post(
                "/api/operating-runtime/" + suffix,
                headers=headers,
                json=payload.model_dump(mode="json"),
            )
            assert response.status_code == 403 and "STANDING_AUTHORITY_CHANGED" in response.text


@pytest.mark.parametrize("workspace", ["scheduled_development"], indirect=True)
def test_shared_database_and_trust_cannot_delegate_runtime_installation(candidate):
    from app.main import create_app

    c = candidate
    intent = start(c)
    configure(c)
    approval = c.authorization.issue_standing(c.worker, intent)
    work, grant, _ = reserve(c, intent, approval)
    preview = RuntimeGrantIntent.model_validate(work.model_dump(exclude={"runtime_grant_id"}))
    renewal = RuntimeGrantRequest(
        **preview.model_dump(),
        previous_grant_id=grant.grant_id,
        expected_grant_plan_sha256=grant.record.plan_sha256,
    )
    other = create_app(database_url=str(c.app.state.engine.url), recover_interrupted_workflow=False)
    try:
        settings = other.state.settings
        settings.self_build_enabled = True
        settings.self_build_repositories_json = c.app.state.settings.self_build_repositories_json
        settings.operating_verifier_trust_json = c.trust.model_dump_json()
        missing = other.state.operating_authorization
        assert missing.trust() == c.trust
        assert missing.runtime_installation is None
        with missing.leases.session_factory() as session:
            assert missing.approval_record(session, approval.policy_id) == approval
            with pytest.raises(DomainError) as denial:
                missing.current(session, approval.policy_id, datetime.now(UTC))
            assert denial.value.code == "STANDING_INSTALLATION_REQUIRED"
        with TestClient(other) as client:
            for suffix, body in (
                ("standing", intent),
                ("standing/receipt", intent),
                ("preview", preview),
                ("grants", renewal),
            ):
                response = client.post(
                    "/api/operating-runtime/" + suffix,
                    headers={"X-Jarvis-Actor-Id": c.worker.actor_id},
                    json=body.model_dump(mode="json"),
                )
                assert (
                    response.status_code == 403
                    and "STANDING_INSTALLATION_REQUIRED" in response.text
                ), response.text
        with pytest.raises(DomainError) as denied:
            other.state.self_build_workspace_service.reserve_under_policy(c.worker, work)
        assert denied.value.code == "STANDING_INSTALLATION_REQUIRED"
    finally:
        other.state.engine.dispose()


def test_standing_scope_preserves_legacy_digest_and_accepts_remote_coding_binding():
    from app.models.development_agent import ContextSelection
    from app.models.development_dispatch import DevelopmentLimits
    from app.models.operational_authorization import StandingDevelopment
    from app.operating_development import _limits

    scope = StandingDevelopment(
        sponsor_id="sponsor",
        reviewer_public_key="a" * 64,
        runtime_actor_id="worker",
        repository_id="repo",
        repository_policy_digest="b" * 64,
        base_sha="c" * 40,
        coding_profiles=("8" * 64,),
        runtime_grants=RuntimeGrantLimits(lifetime_seconds=120, maximum_renewals=10),
        source_validation=SourceValidationLimits(
            allowed_paths=(DOC,),
            allowed_gates=("repository_integrity",),
            validation_policy_sha256="c" * 64,
            lifetime_seconds=600,
        ),
    )
    dumped = scope.model_dump(mode="json")
    assert "remote_coding_bindings" not in dumped
    remote = StandingDevelopment.model_validate(
        dumped | {"remote_coding_bindings": ["d" * 64], "coding_profiles": []}
    )
    local_limits = DevelopmentLimits(
        provider="ollama",
        model="coder",
        local_endpoint="http://127.0.0.1:11434",
        coding_profile_sha256="8" * 64,
        queued_for_worker=True,
        maximum_dispatches=1,
        completion_criteria=("Implement the reviewed change.",),
    )
    remote_limits = DevelopmentLimits(
        provider="gemini",
        model="gemini-fixture",
        hosted_route_digest="e" * 64,
        coding_qualification_sha256="d" * 64,
        queued_for_worker=True,
        maximum_dispatches=1,
        completion_criteria=("Implement the reviewed change.",),
    )
    selection = ContextSelection(paths=(DOC,))
    _limits(scope, selection, local_limits)
    with pytest.raises(DomainError) as denied:
        _limits(scope, selection, remote_limits)
    assert denied.value.code == "STANDING_DEVELOPMENT_LIMITS"
    _limits(remote, selection, remote_limits)
    with pytest.raises(DomainError):
        _limits(remote, selection, local_limits)
    mixed = StandingDevelopment.model_validate(dumped | {"remote_coding_bindings": ["d" * 64]})
    _limits(mixed, selection, local_limits)
    _limits(mixed, selection, remote_limits)

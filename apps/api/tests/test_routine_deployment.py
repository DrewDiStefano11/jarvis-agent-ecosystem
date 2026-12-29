"""Routine release checks exercise service interruption and recovery on isolated data."""

from contextlib import contextmanager
from hashlib import sha256

import pytest
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import OutboxEventRow, SystemStateRow
from app.main import create_app
from app.models.development_validation import CodeState, FileChange
from app.routine_changes import Risk
from app.routine_deployment import (
    ApplicationRelease,
    DeploymentWindow,
    _check,
    deploy,
    require_idle,
)
from tests.test_routine_changes import CODE, DATA, DOC, change
from tests.test_routine_integration import BASE, HEAD, MERGED, T1
from tests.test_task_leases import database_url


def release(item):
    return ApplicationRelease(
        policy_id="policy-1",
        repository_id=1,
        revision=MERGED,
        tree=T1,
        risk=Risk.LOW,
        code=CodeState(
            repository_identity="github.com/operator/repository",
            base_sha=BASE,
            head_sha=HEAD,
            changes=(
                FileChange(
                    path=item.path,
                    before_hash=sha256(item.before).hexdigest(),
                    after_hash=sha256(item.after).hexdigest(),
                    before_mode=item.before_mode,
                    after_mode=item.after_mode,
                ),
            ),
        ),
    )


class Host:
    allowed_paths = (DOC, DATA)

    def __init__(self):
        self.item = change()
        self.ref = BASE
        self.running = True
        self.instance = self.owner = "original"
        self.phase = "closed"
        self.active = None
        self.result = None
        self.steps = []
        self.fail = ""
        self.locked = False
        self.backups = ["earlier"]
        self.original_data = object()
        self.database = self.original_data

    def _step(self, name):
        assert self.locked
        self.steps.append(name)
        if name == self.fail:
            raise DomainError("TEST_HOST_UNAVAILABLE", "simulated host fault", 409)

    @contextmanager
    def exclusive(self):
        assert not self.locked
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def inspect(self, candidate):
        self._step("inspect")
        return self.active, self.result

    def guard(self, candidate):
        self._step("guard")

    def recovery_guard(self, candidate):
        self._step("recovery_guard")
        return self.phase, self.owner

    def reconcile(self, candidate, owner):
        _check(self.instance == owner, "ROUTINE_SUPERVISOR_CHANGED")
        return self.ref, self.running

    def confirm(self, revision):
        _check(self.running and self.instance == self.owner and self.ref == revision)

    def changes(self, candidate):
        self._step("changes")
        return [self.item]

    def health(self, revision, *, observed=None):
        if observed:
            observed(self.instance)
        self._step("health-" + revision)
        assert self.running and self.ref == revision

    def backup(self, candidate):
        self._step("backup")
        self.backups.append("new")
        return "7" * 64

    def enter(self, candidate):
        self._step("enter")
        assert self.active is None
        self.active = candidate

    def record(self, candidate, phase, data):
        assert self.active == candidate
        self._step(phase)
        self.phase = phase
        if "owner" in data:
            self.owner = data["owner"]

    def stop(self, candidate, *, before_effect):
        before_effect()
        self._step("stop")
        assert self.active == candidate
        self.running = False

    def switch(self, candidate, revision, *, before_effect):
        before_effect()
        self._step("switch-" + revision)
        assert not self.running
        self.ref = revision

    def start(self, revision, *, before_effect):
        if self.fail == "start-" + revision:
            self._step(self.fail)  # explicit rejection before issuing the start
        before_effect()
        self._step("start-" + revision)
        self.instance = "new-" + revision
        assert self.ref == revision and not self.running
        self.running = True

    def finish(self, candidate, state):
        assert self.active == candidate
        self._step(state)
        self.active = None
        self.result = state


def test_routine_rollout_once_without_operator_or_independent_windows_prompt():
    host = Host()
    candidate = release(host.item)
    assert deploy(host, candidate) == "deployed"
    assert host.ref == MERGED and host.running and host.active is None
    assert host.database is host.original_data and host.backups == ["earlier", "new"]
    assert (
        host.steps.index("backup") < host.steps.index("stop") < host.steps.index("switch-" + MERGED)
    )
    assert host.steps.index("health-" + MERGED) < host.steps.index("deployed")
    assert deploy(host, candidate) == "deployed"
    assert host.steps.count("stop") == 1


@pytest.mark.parametrize(
    "fault", ["guard", "inspect", "changes", "health-" + BASE, "enter", "backup"]
)
def test_unready_host_never_interrupts_prior_release(fault):
    host = Host()
    host.fail = fault
    with pytest.raises(DomainError):
        deploy(host, release(host.item))
    assert "stop" not in host.steps and host.running and host.ref == BASE
    assert host.database is host.original_data


@pytest.mark.parametrize(
    "fault", ["switch-" + MERGED, "start-" + MERGED, "health-" + MERGED, "deployed"]
)
def test_failed_deployment_restores_compatible_application_only_once(fault):
    host = Host()
    host.fail = fault
    candidate = release(host.item)
    assert deploy(host, candidate) == "rolled_back"
    assert host.ref == BASE and host.running and host.active is None
    assert host.database is host.original_data and host.backups == ["earlier", "new"]
    assert deploy(host, candidate) == "rolled_back"
    assert host.steps.count("switch-" + MERGED) == 1


def test_interrupted_switch_recovers_before_any_repeat_and_never_overwrites_a_different_release():
    host = Host()
    candidate = release(host.item)
    host.active = candidate
    host.ref = MERGED
    host.phase = "switch_requested"
    host.running = False
    assert deploy(host, candidate) == "rolled_back"
    assert "switch-" + MERGED not in host.steps and host.ref == BASE
    host.active = release(change(DATA))
    host.result = None
    with pytest.raises(DomainError):
        deploy(host, candidate)


def test_uncertain_rollback_preserves_maintenance_and_evidence():
    host = Host()
    host.active = candidate = release(host.item)
    host.ref = MERGED
    host.phase = "started"
    host.fail = "switch-" + BASE
    with pytest.raises(DomainError):
        deploy(host, candidate)
    assert host.active == candidate and "rolled_back" not in host.steps


@pytest.mark.parametrize(
    "path", ["scripts/jarvis.ps1", "apps/api/app/operating_integration.py", "AGENTS.md"]
)
def test_untrusted_release_cannot_deploy_even_when_listed(path):
    host = Host()
    host.item = change(path)
    host.allowed_paths = (path,)
    with pytest.raises(DomainError):
        deploy(host, release(host.item))
    assert host.ref == BASE and "stop" not in host.steps


def test_deployment_remeasures_bytes_even_after_merge():
    host = Host()
    candidate = release(host.item)
    host.item = change(after="edited after approval")
    with pytest.raises(DomainError):
        deploy(host, candidate)
    assert "stop" not in host.steps


def test_window_fences_real_lease_acquisition_and_writes_outbox_atomically(tmp_path):
    app = create_app(database_url=database_url(tmp_path / "maintenance.db"))
    try:
        leases = app.state.task_leases
        worker = leases.register_worker("builder", "builder", lease_seconds=300)
        window = DeploymentWindow(app)
        candidate = release(change())
        with leases._write() as session:
            window.enter(session, candidate, "task-demo")
        assert leases.acquire_task(worker.id) is None
        with pytest.raises(DomainError, match="maintenance"):
            leases.repository.reset()
        with leases._write() as session:
            state = session.get(SystemStateRow, 1)
            original = state.event_session_id
            state.event_session_id = "rotated"
        try:
            with leases.session_factory() as session:
                assert window.active(session) == candidate
        finally:
            with leases._write() as session:
                session.get(SystemStateRow, 1).event_session_id = original
        with leases._write() as session:
            assert window.active(session) == candidate
            assert session.scalar(
                select(OutboxEventRow).where(
                    OutboxEventRow.event_type == "routine_release.admission_closed"
                )
            )
            window.finish(session, candidate, "task-demo", "rolled_back")
        assert leases.acquire_task(worker.id) is not None
        with leases._write() as session:
            with pytest.raises(DomainError):
                require_idle(session)
            session.get(SystemStateRow, 1).emergency_stop = True
        with leases._write() as session:
            with pytest.raises(DomainError):
                window.enter(session, candidate, "task-demo")
    finally:
        app.state.engine.dispose()


def test_deployment_waits_for_process_claims_and_blocks_new_admission(tmp_path):
    from app.github_publication.capacity import PublicationSlots
    from app.repositories.process_slots import CapacityUnavailable

    app = create_app(database_url=database_url(tmp_path / "capacity.db"))
    try:
        leases = app.state.task_leases
        slots = PublicationSlots(leases.session_factory)
        claim = slots.try_acquire(60, scope="1" * 64)
        assert claim
        candidate = release(change())
        window = DeploymentWindow(app)
        with pytest.raises(DomainError):
            with leases._write() as session:
                window.enter(session, candidate, "task-demo")
        slots.release(claim)
        with leases._write() as session:
            window.enter(session, candidate, "task-demo")
        with pytest.raises(CapacityUnavailable):
            slots.try_acquire(60, scope="2" * 64)
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize("kind", ["guest_boot_claim", "containment_entry", "native_delivery"])
def test_ambiguous_native_history_blocks_rollout_across_sessions(tmp_path, kind):
    app = create_app(database_url=database_url(tmp_path / "unsettled.db"))
    try:
        leases = app.state.task_leases
        with leases._write() as session:
            app.state.operating_authorization.emit(
                session,
                "development_validation." + kind,
                "task-demo",
                "builder",
                {"effectId": "unsettled", "entry": {"kind": "claimed"}},
            )
        with leases._write() as session:
            session.get(SystemStateRow, 1).event_session_id = "rotated"
        with leases.session_factory() as session:
            with pytest.raises(DomainError) as held:
                require_idle(session)
            assert held.value.code == "ROUTINE_NATIVE_SETTLEMENT_REQUIRED"
    finally:
        app.state.engine.dispose()


def test_vm_boot_and_uncertain_stop_hold_until_matching_reconciliation(tmp_path):
    from datetime import UTC, datetime
    from uuid import uuid4

    from app.development_validation.planner import digest
    from app.models.hyper_v_control import HyperVBinding, HyperVObservation
    from app.models.validation_cleanup import ContainmentEntry
    from app.validation_journal.guest_boot import GuestBootClaim

    app = create_app(database_url=database_url(tmp_path / "claim.db"))
    try:
        leases = app.state.task_leases
        emit = app.state.operating_authorization.emit
        now, vm, pin = datetime.now(UTC), uuid4(), "a" * 64
        binding = HyperVBinding(
            host_identity="host",
            host_machine_guid=uuid4(),
            vm_id=vm,
            ownership_digest=pin,
            provisioning_digest=pin,
            capsule_digest=pin,
        )
        claim = GuestBootClaim(
            journal_id="journal",
            started_digest=pin,
            attachment_id="media",
            registration_id="registration",
            enrollment_id="guest",
            vm_id=vm,
            command_run_id="command",
            capsule_digest=pin,
            plan_hash=pin,
            stop_approval_id="stop",
            activation_digest=pin,
            deadline=now,
        )
        off = HyperVObservation(
            binding=binding,
            observed_at=now,
            state="off",
            memory_assigned_bytes=0,
            memory_startup_bytes=4096,
            cpu_count=1,
            host_vm_uptime_seconds=0,
            host_cpu_usage_percent=0,
            connected_network_adapters=0,
            checkpoint_count=0,
            dynamic_memory=False,
            automatic_start="nothing",
        )
        previous = "0" * 64
        for seq, kind in enumerate(("intent", "claimed", "uncertain", "reconciled"), 1):
            item = ContainmentEntry.model_construct(
                effect_id="containment-" + digest(["owned-vm-stop-v1", pin])[:40],
                approval_id="stop",
                plan_hash=pin,
                sequence=seq,
                previous_digest=previous,
                kind=kind,
                timestamp=now,
                observation=off if seq == 4 else None,
            )
            body = item.model_dump(mode="json", exclude={"entry_digest"})
            previous = body["entry_digest"] = digest(body)
            with leases._write() as session:
                emit(
                    session,
                    "development_validation.containment_entry",
                    "task-demo",
                    "builder",
                    {"effectId": item.effect_id, "entry": body},
                )
                if seq == 1:
                    emit(
                        session,
                        "development_validation.guest_boot_claim",
                        "task-demo",
                        "builder",
                        {"claim": claim.model_dump(mode="json")},
                    )
            with leases.session_factory() as session:
                if seq < 4:
                    with pytest.raises(DomainError) as held:
                        require_idle(session)
                    assert held.value.code == "ROUTINE_NATIVE_SETTLEMENT_REQUIRED"
                else:
                    require_idle(session)
    finally:
        app.state.engine.dispose()


def test_moderate_release_waits_for_affected_domain_results():
    host = Host()
    host.allowed_paths = (CODE,)
    host.item = change(CODE, "x = 1", "x = 2")
    candidate = release(host.item).model_copy(update={"risk": Risk.MODERATE})
    with pytest.raises(DomainError) as held:
        deploy(host, candidate)
    assert held.value.code == "ROUTINE_DOMAIN_VALIDATION_REQUIRED"
    assert host.steps == ["inspect", "guard", "changes"]


def _journal_host(app, candidate):
    from types import SimpleNamespace

    from app.operating_rollout import WindowsRollout
    from app.self_build.policy import digest

    pins = SimpleNamespace(
        allow_application_recovery=True,
        checkout=SimpleNamespace(repository_id=candidate.repository_id),
        model_dump=lambda **kwargs: {"fixture": "recovery-enrollment"},
    )
    approval = SimpleNamespace(
        policy_id=candidate.policy_id, policy=SimpleNamespace(task_id="task-demo")
    )
    host = SimpleNamespace(
        auth=app.state.operating_authorization,
        leases=app.state.task_leases,
        window=DeploymentWindow(app),
        pins=pins,
        fingerprint=digest(pins.model_dump()),
        integration=SimpleNamespace(guard=lambda: None),
        settlement_guard=lambda: None,
        task=lambda: None,
        _boundary=lambda: None,
        _bound=lambda *args, **kwargs: (approval, None, None),
        owned="original",
        _release_review=None,
    )
    host._recovery_binding = lambda *args: WindowsRollout._recovery_binding(host, *args)
    return host


def _prepare_journal(host, candidate, tmp_path):
    """Script only the external observation for local recovery tests."""
    from time import time
    from types import SimpleNamespace

    from app.github_publication.reviewer_app import VerifiedReviewProof
    from app.operating_rollout import WindowsRollout
    from app.routine_integration import Result

    host.ci = (19, 1)
    host.window_initialized = False
    host.checkout = SimpleNamespace(fetch=lambda _: None)
    original = host._bound
    result = Result("merged", candidate.tree, candidate.risk, candidate.revision)
    host._bound = lambda *a, **kw: (original(*a, **kw)[0], {}, result)

    def verified(*args, review_proofs):
        issued = int(time())
        raw = f"{issued}:fixture".encode()
        path = tmp_path / "review-fixture"
        path.write_bytes(raw)
        review_proofs.append(VerifiedReviewProof(issued, path, sha256(raw).digest()))
        return host.ci

    host._remote = verified
    WindowsRollout.guard(host, candidate)


def test_forward_cutover_requires_enrolled_recovery():
    from types import SimpleNamespace

    from app.operating_rollout import WindowsRollout

    host = SimpleNamespace(pins=SimpleNamespace(allow_application_recovery=False))
    with pytest.raises(DomainError) as denied:
        WindowsRollout.guard(host, release(change()))
    assert denied.value.code == "ROUTINE_RECOVERY_UNAUTHORIZED"


def test_interrupted_backup_cannot_stop_healthy_service_on_recovery(tmp_path):
    from app.operating_rollout import WindowsRollout

    app = create_app(database_url=database_url(tmp_path / "recovery.db"))
    try:
        candidate = release(change())
        host = _journal_host(app, candidate)
        _prepare_journal(host, candidate, tmp_path)
        WindowsRollout.enter(host, candidate)
        assert WindowsRollout.recovery_guard(host, candidate) == ("closed", "original")
        WindowsRollout.record(host, candidate, "backup_verified", {"sha256": "7" * 64})
        WindowsRollout.recovery_guard(host, candidate)
        for guard in (None, lambda: False, lambda: "uncertain"):
            host.settlement_guard = guard
            with pytest.raises(DomainError) as denied:
                WindowsRollout.recovery_guard(host, candidate)
            assert denied.value.code == "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED"
        host.settlement_guard = lambda: None
        host.pins.allow_application_recovery = False
        assert WindowsRollout.recovery_guard(host, candidate) == ("backup_verified", "original")
        host.pins.allow_application_recovery = True
        with host.leases._write() as session:
            host.window.finish(session, candidate, "task-demo", "deferred")
            host.window.enter(session, candidate, "task-demo", owner="original")
        with pytest.raises(DomainError) as stale:
            WindowsRollout.recovery_guard(host, candidate)
        assert stale.value.code == "ROUTINE_RECOVERY_POINT_INVALID"
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize("phase", ["stop", "switch", "start", "deployed"])
def test_rollout_forward_effects_recheck_after_durable_intent(phase):
    host = Host()
    candidate = release(host.item)
    requested = {
        "stop": "stop_requested",
        "switch": "switch_requested",
        "start": "start_requested",
        "deployed": "health-" + MERGED,
    }

    def guard(current):
        assert current == candidate
        if host.steps[-1] == requested[phase]:
            raise DomainError("TEST_REVOKED", "revoked", 409)
        host._step("guard")

    def recovery_guard(current):
        assert current == candidate
        raise DomainError("TEST_RECOVERY_FORBIDDEN", "no recovery delegation", 409)

    host.guard = guard
    host.recovery_guard = recovery_guard
    with pytest.raises(DomainError):
        deploy(host, candidate)
    assert host.active == candidate
    effect = {
        "stop": "stop",
        "switch": "switch-" + MERGED,
        "start": "start-" + MERGED,
        "deployed": "deployed",
    }[phase]
    assert effect not in host.steps
    assert "switch-" + BASE not in host.steps


@pytest.mark.parametrize("lost_at", range(1, 5))
def test_rollback_checks_separate_authority_before_each_effect(lost_at):
    host = Host()
    host.active = candidate = release(host.item)
    host.ref = MERGED
    host.phase = "started"

    def recovery_guard(current):
        assert current == candidate
        host._step("recovery_guard")
        if host.steps.count("recovery_guard") == (2, 4, 6, 7)[lost_at - 1]:
            raise DomainError("TEST_RECOVERY_FORBIDDEN", "recovery authority withdrawn", 409)
        return host.phase, host.owner

    host.recovery_guard = recovery_guard
    with pytest.raises(DomainError):
        deploy(host, candidate)
    assert host.active == candidate
    assert ("stop", "switch-" + BASE, "start-" + BASE, "rolled_back")[lost_at - 1] not in host.steps


@pytest.mark.parametrize("phase", ["backup_verified", "stop_requested"])
def test_recovery_defers_untouched_base_after_backup(phase):
    host = Host()
    host.phase = phase
    host.active = candidate = release(host.item)
    assert deploy(host, candidate) == "deferred"
    assert host.running and host.instance == "original" and host.active is None
    assert host.steps == ["inspect", "recovery_guard", "deferred"]


def test_guard_rejection_before_stop_does_not_restart_healthy_base():
    host = Host()
    candidate = release(host.item)

    def guard(current):
        if host.phase == "stop_requested":
            raise DomainError("DENIED", "guard failed", 409)

    host.guard = guard
    assert deploy(host, candidate) == "deferred"
    assert host.running and host.instance == "original" and "stop" not in host.steps


@pytest.mark.parametrize(
    "phase,running,ref",
    [
        ("start_issued", False, MERGED),
        ("start_issued", True, MERGED),
        ("rollback_start_issued", True, BASE),
        ("started", False, MERGED),
        ("stop_issued", True, BASE),
        ("switch_requested", True, MERGED),
        ("backup_verified", False, BASE),
        ("rollback_started", True, MERGED),
        ("unknown", False, MERGED),
    ],
)
def test_uncertain_recovery_never_replays_effects(phase, running, ref):
    host = Host()
    host.phase, host.running, host.ref = phase, running, ref
    host.active = candidate = release(host.item)
    with pytest.raises(DomainError):
        deploy(host, candidate)
    assert host.active == candidate
    assert host.steps == ["inspect", "recovery_guard"]


@pytest.mark.parametrize(
    "phase,ref", [("backup_verified", BASE), ("started", MERGED), ("rollback_started", BASE)]
)
def test_fresh_runner_does_not_adopt_a_replacement(phase, ref):
    host = Host()
    host.phase, host.ref = phase, ref
    host.instance = "replacement"
    host.active = candidate = release(host.item)
    with pytest.raises(DomainError):
        deploy(host, candidate)
    assert host.active == candidate and host.running and "stop" not in host.steps


@pytest.mark.parametrize("rollback", [False, True])
@pytest.mark.parametrize("change_during_guard", ["exit", "replacement", "revision"])
def test_last_guard_cannot_accept_a_different_service(rollback, change_during_guard):
    host = Host()
    candidate = release(host.item)
    expected = BASE if rollback else MERGED
    if rollback:
        host.fail = "switch-" + MERGED

    def guard(current):
        if host.phase == ("rollback_started" if rollback else "started"):
            if change_during_guard == "exit":
                host.running = False
            elif change_during_guard == "replacement":
                host.instance = "replacement"
            else:
                host.ref = "9" * 40
        return host.phase, host.owner

    if rollback:
        host.recovery_guard = guard
    else:
        host.guard = guard
    with pytest.raises(DomainError):
        deploy(host, candidate)
    assert "health-" + expected in host.steps
    assert host.active == candidate and host.result is None
    assert host.steps.count("stop") == 1


@pytest.mark.parametrize("verdict", ["deployed", "rolled_back"])
def test_replay_binds_current_owner_and_holds_window_on_last_read(tmp_path, verdict):
    from app.operating_rollout import WindowsRollout

    app = create_app(database_url=database_url(tmp_path / "replay.db"))
    try:
        candidate = release(change())
        host = _journal_host(app, candidate)
        _prepare_journal(host, candidate, tmp_path)
        WindowsRollout.enter(host, candidate)

        def step(phase, **data):
            WindowsRollout.record(host, candidate, phase, data)

        step("backup_verified", sha256="1" * 64)
        assert WindowsRollout.recovery_guard(host, candidate) == ("backup_verified", "original")
        with pytest.raises(DomainError):
            step("started", owner="unclaimed")
        for phase in [
            "stop_requested",
            "stop_issued",
            "switch_requested",
            "start_requested",
            "start_issued",
        ]:
            step(phase)
        with pytest.raises(DomainError):
            step("started", owner="original")
        step("started", owner="new")
        if verdict == "rolled_back":
            for phase in [
                "rollback_stop_issued",
                "rollback_switch_requested",
                "rollback_start_issued",
            ]:
                step(phase)
            step("rollback_started", owner="restored")
        expected = "new" if verdict == "deployed" else "restored"
        phase, owner = WindowsRollout.recovery_guard(host, candidate)
        assert owner == expected
        assert phase == ("started" if verdict == "deployed" else "rollback_started")
        host.owned = "replacement"
        with pytest.raises(DomainError):
            WindowsRollout.finish(host, candidate, verdict)
        host.owned = expected
        checks = []

        def confirm(revision, *, probe):
            checks.append((revision, probe))
            raise DomainError("TEST_CHANGED", "service changed", 409)

        host.confirm = confirm
        with pytest.raises(DomainError, match="service changed"):
            WindowsRollout.finish(host, candidate, verdict)
        assert checks == [(MERGED if verdict == "deployed" else BASE, False)]
        with host.leases.session_factory() as session:
            assert host.window.active(session) == candidate
        host.confirm = lambda *args, **kwargs: None
        WindowsRollout.finish(host, candidate, verdict)
        with host.leases.session_factory() as session:
            assert host.window.active(session) is None
    finally:
        app.state.engine.dispose()


@pytest.mark.parametrize(
    "phase",
    [
        "closed",
        "backup_verified",
        "stop_requested",
        "stop_issued",
        "switch_requested",
        "start_requested",
        "start_issued",
        "started",
    ],
)
def test_revocation_never_grants_forward_authority_and_settles_owned_cutover(tmp_path, phase):
    from app.operating_rollout import WindowsRollout
    from app.operational_authorization import POLICY_REVOKED

    app = create_app(database_url=database_url(tmp_path / "revoked.db"))
    try:
        candidate = release(change())
        journal = _journal_host(app, candidate)
        host = Host()
        _prepare_journal(journal, candidate, tmp_path)
        WindowsRollout.enter(journal, candidate)
        host.active = candidate
        steps = [
            ("closed", {}),
            ("backup_verified", {"sha256": "7" * 64}),
            ("stop_requested", {}),
            ("stop_issued", {}),
            ("switch_requested", {}),
            ("start_requested", {}),
            ("start_issued", {}),
            ("started", {"owner": "candidate"}),
        ]
        offset = [key for key, _ in steps].index(phase)
        for name, data in steps[1 : offset + 1]:
            WindowsRollout.record(journal, candidate, name, data)
        original = journal._bound

        def forward(session, *args, **kwargs):
            if journal.auth.linked_event(session, original(session)[0], POLICY_REVOKED):
                _check(False, "ROUTINE_AUTHORITY_CHANGED")
            return original(session, *args, **kwargs)

        journal._bound = forward
        with journal.leases._write() as session:
            journal.auth.emit(
                session,
                POLICY_REVOKED,
                "task-demo",
                "operator",
                {"policy_id": candidate.policy_id},
            )
        with journal.leases.session_factory() as session, pytest.raises(DomainError):
            journal._bound(session, candidate)
        if phase == "start_issued":
            # A successful scheduler start can be observed after revocation.
            WindowsRollout.record(journal, candidate, "started", {"owner": "candidate"})
        if offset >= 3:
            host.running = offset >= 6
            host.ref = MERGED if offset >= 5 else BASE
            if host.running:
                host.owner = host.instance = "candidate"
        host.inspect = lambda current: WindowsRollout.inspect(journal, current)
        host.recovery_guard = lambda current: WindowsRollout.recovery_guard(journal, current)
        host.guard = lambda *_: pytest.fail("Recovery tried to use forward authority")
        record = host.record

        def step(current, name, data):
            WindowsRollout.record(journal, current, name, data)
            record(current, name, data)

        host.record = step
        finish = host.finish

        def settle(current, status):
            journal.owned = host.owner
            journal.confirm = lambda revision, *, probe: host.confirm(revision)
            WindowsRollout.finish(journal, current, status)
            finish(current, status)

        host.finish = settle
        assert deploy(host, candidate) == ("deferred" if offset < 3 else "rolled_back")
        assert host.running and host.ref == BASE
        assert ("stop" in host.steps) is (offset >= 6)
        assert "start-" + MERGED not in host.steps
        with journal.leases.session_factory() as session:
            assert journal.window.active(session) is None
    finally:
        app.state.engine.dispose()

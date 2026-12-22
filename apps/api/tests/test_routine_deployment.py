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
    deploy,
    require_idle,
)
from tests.test_routine_changes import DATA, DOC, change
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

    def changes(self, candidate):
        self._step("changes")
        return [self.item]

    def health(self, revision):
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

    def stop(self, candidate):
        self._step("stop")
        assert self.active == candidate
        self.running = False

    def switch(self, candidate, revision):
        self._step("switch-" + revision)
        assert not self.running
        self.ref = revision

    def start(self, revision):
        self._step("start-" + revision)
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

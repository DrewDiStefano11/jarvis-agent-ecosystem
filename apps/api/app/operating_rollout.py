"""External owner-side release runner. No model, HTTP or arbitrary command entry point."""

from datetime import UTC, datetime

from app.github_publication.transport import GitHubReader
from app.github_publication.validation_consumer import require_guard
from app.github_publication.windows_credential_reader import WindowsCredentialBroker
from app.operating_release import _latest, merged_release, release_proof, request_measurement
from app.routine_deployment import (
    ISSUER,
    OPENED,
    DeploymentWindow,
    _check,
    deploy,
    require_idle,
)
from app.routine_integration import RoutineIntegrator
from app.runtime_supervisor.config import _sqlite_path
from app.runtime_supervisor.release_checkout import deployment_backup
from app.runtime_supervisor.release_windows import WindowsServices, exclusive
from app.self_build.policy import digest

STEP = "routine_release.deploy_step"


def enrolled_release(integration, session, ref, pins_digest):
    approved = integration.authorized(session, ref)
    auth = integration.auth
    scope = auth.trust().standing
    _check(scope.deployment_scope_sha256 == pins_digest, "ROUTINE_INSTALLER_CHANGED")
    result = merged_release(auth, session, ref)
    _check(approved == result[0])
    return result


def _result(auth, session, approval, candidate):
    event = _latest(auth, session, approval, OPENED)
    if event is None:
        return None
    data = event.payload["payload"]
    value = candidate.model_dump(mode="json")
    _check(
        event.actor == ISSUER
        and data["sha256"] == digest(value)
        and data["release"] == value
        and data["status"] in {"deferred", "deployed", "rolled_back"}
    )
    return None if data["status"] == "deferred" else data["status"]


class WindowsRollout(WindowsServices):
    def __init__(self, integration, config, pins, ref):
        super().__init__(config, pins)
        self.integration = integration
        self.auth = integration.auth
        self.window = DeploymentWindow(integration.app)
        self.leases = self.auth.leases
        self.ref = ref
        self.fingerprint = digest(pins.model_dump(mode="json"))
        self.allowed_paths = pins.checkout.allowed_paths
        _check(
            set(integration.scope.allowed_paths).issubset(self.allowed_paths)
            and pins.checkout.repository_id == integration.service.target.repository_id
            and pins.checkout.repository_identity
            == (
                f"github.com/{integration.service.target.owner}/{integration.service.target.name}".lower()
            ),
            "ROUTINE_INSTALLER_CHANGED",
        )

    def exclusive(self):
        return exclusive(self.config.coordination_home / "routine-deploy.lock")

    def changes(self, candidate):
        return self.checkout.changes(candidate)

    def _bound(self, session, release, *, fresh=False):
        approval, current, evidence, result = enrolled_release(
            self.integration, session, self.ref, self.fingerprint
        )
        _check(
            current == release
            and _sqlite_path(self.config.repository, str(session.bind.url))
            == self.pins.database.resolve(),
            "ROUTINE_DEPLOYMENT_CHANGED",
        )
        if fresh:
            _check(
                release_proof(self.auth, session, approval, release), "ROUTINE_INSTALLATION_EXPIRED"
            )
        return approval, evidence, result

    def inspect(self, candidate):
        with self.leases.session_factory() as session:
            approval, _, _ = self._bound(session, candidate)
            active = self.window.active(session)
            terminal = _result(self.auth, session, approval, candidate)
        return active, terminal

    def _boundary(self):
        require_guard(
            self.integration.service.validation.boundary_guard, "ROUTINE_ISOLATION_UNCONFIRMED"
        )
        self.files()
        self.task()

    def guard(self, candidate):
        self._boundary()
        with self.leases.session_factory() as session:
            require_idle(session)
            _, evidence, result = self._bound(session, candidate, fresh=True)
            _check(self.window.active(session) in (None, candidate))
        reader = GitHubReader(
            self.integration.service.target,
            WindowsCredentialBroker("Jarvis/GitHub/routine-integration"),
        )
        try:
            if self.window_initialized:
                state = reader.base_details()
                _check(
                    state["protected"] is True and state["sha"] == candidate.revision,
                    "ROUTINE_MAIN_MOVED",
                )
            else:
                engine = RoutineIntegrator(reader, self.integration.scope)
                passed = engine.validate_release(
                    evidence, "codex/" + self.ref.workspace_id, candidate.code, result
                )
                _check(passed == self.ci, "ROUTINE_RELEASE_CI_CHANGED")
                self.checkout.fetch(candidate)
        finally:
            reader.close()

    def enter(self, candidate):
        self._boundary()
        with self.leases._write() as session:
            approval, _, _ = self._bound(session, candidate, fresh=True)
            _check(_result(self.auth, session, approval, candidate) is None)
            self.window.enter(session, candidate, approval.policy.task_id)
        self.window_initialized = True
        self.leases.repository.refresh_event_cursor()

    def backup(self, candidate):
        return deployment_backup(self.config, self.pins.checkout, candidate)

    def record(self, candidate, phase, data):
        with self.leases._write() as session:
            require_idle(session)
            approval, _, _ = self._bound(session, candidate)
            _check(self.window.active(session) == candidate)
            self.auth.emit(
                session,
                STEP,
                approval.policy.task_id,
                ISSUER,
                {
                    "policy_id": candidate.policy_id,
                    "revision": candidate.revision,
                    "phase": phase,
                    "data": data,
                    "at": datetime.now(UTC).isoformat(),
                },
            )
        self.leases.repository.refresh_event_cursor()

    def finish(self, candidate, status):
        with self.leases._write() as session:
            approval, _, _ = self._bound(session, candidate, fresh=status == "deployed")
            self.window.finish(session, candidate, approval.policy.task_id, status)
        self.leases.repository.refresh_event_cursor()

    def advance(self):
        with self.leases.session_factory() as session:
            approval, candidate, evidence, result = enrolled_release(
                self.integration, session, self.ref, self.fingerprint
            )
            active = self.window.active(session)
            self.window_initialized = active is not None
            terminal = _result(self.auth, session, approval, candidate)
            if active is None and terminal is None:
                require_idle(session)
        if active is not None or terminal is not None:
            return deploy(self, candidate)
        # Do not schedule a heavy installation measurement for a pending CI run.
        reader = GitHubReader(
            self.integration.service.target,
            WindowsCredentialBroker("Jarvis/GitHub/routine-integration"),
        )
        try:
            engine = RoutineIntegrator(reader, self.integration.scope)
            self.ci = engine.validate_release(
                evidence, "codex/" + self.ref.workspace_id, candidate.code, result
            )
        finally:
            reader.close()
        if not request_measurement(self.integration, self.ref):
            return "installation_pending"
        return deploy(self, candidate)

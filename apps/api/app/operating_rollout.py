"""External owner-side release runner. No model, HTTP or arbitrary command entry point."""

import re
from datetime import UTC, datetime

from sqlalchemy import select

from app.db.models import AuditEventRow
from app.github_publication.transport import GitHubReader
from app.github_publication.validation_consumer import require_guard
from app.github_publication.windows_credential_reader import WindowsCredentialBroker
from app.operating_integration import StableCredential
from app.operating_release import _latest, merged_release, release_proof, request_measurement
from app.routine_deployment import (
    CLOSED,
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


def require_read_only(reader):
    permissions = reader.repository().get("permissions")
    _check(
        isinstance(permissions, dict)
        and permissions.get("admin") is False
        and permissions.get("push") is False
        and permissions.get("pull") is True
        and permissions.get("maintain") is False
        and permissions.get("triage") is False,
        "ROUTINE_READ_ONLY_CREDENTIAL_REQUIRED",
    )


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
    def __init__(self, integration, config, pins, ref, *, settlement_guard):
        super().__init__(config, pins)
        self.settlement_guard = settlement_guard
        self.reader_credential = StableCredential(
            WindowsCredentialBroker("Jarvis/GitHub/routine-release-reader")
        )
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
        _check(
            digest(self.pins.model_dump(mode="json")) == self.fingerprint,
            "ROUTINE_INSTALLER_CHANGED",
        )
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

    def recovery_guard(self, candidate):
        # Recovery is an independent protected service pin, never inferred from
        # merge authority, check success or a failed deployment. It cannot waive
        # emergency stop, revoked enrollment or a conflicting maintenance window.
        _check(self.pins.allow_application_recovery, "ROUTINE_RECOVERY_UNAUTHORIZED")
        self._boundary()
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        with self.leases.session_factory() as session:
            require_idle(session)
            approval, _, _ = self._bound(session, candidate)
            _check(self.window.active(session) == candidate)
            # Admission closes before backup. A crash in that interval must
            # never trigger a service interruption on the next reconciliation.
            closed = _latest(self.auth, session, approval, CLOSED)
            _check(closed and closed.actor == ISSUER)
            data = AuditEventRow.payload["payload"]
            proofs = session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.event_session_id == closed.event_session_id,
                    AuditEventRow.sequence_number > closed.sequence_number,
                    AuditEventRow.task_id == approval.policy.task_id,
                    AuditEventRow.actor == ISSUER,
                    AuditEventRow.event_type == STEP,
                    data["policy_id"].as_string() == candidate.policy_id,
                    data["revision"].as_string() == candidate.revision,
                    data["phase"].as_string() == "backup_verified",
                )
                .limit(2)
            ).all()
            _check(
                len(proofs) == 1
                and re.fullmatch("[0-9a-f]{64}", proofs[0].payload["payload"]["data"]["sha256"]),
                "ROUTINE_RECOVERY_POINT_INVALID",
            )

    def guard(self, candidate):
        self._boundary()
        with self.leases.session_factory() as session:
            require_idle(session)
            _, evidence, result = self._bound(session, candidate, fresh=True)
            _check(self.window.active(session) in (None, candidate))
        reader = GitHubReader(self.integration.service.target, self.reader_credential)
        try:
            require_read_only(reader)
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
        # The remote checks can take time. Re-read local authority after I/O.
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        with self.leases.session_factory() as session:
            require_idle(session)
            self._bound(session, candidate, fresh=True)
            expected = candidate if self.window_initialized else None
            _check(self.window.active(session) == expected)

    def enter(self, candidate):
        self._boundary()
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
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
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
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
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        reader = GitHubReader(self.integration.service.target, self.reader_credential)
        try:
            require_read_only(reader)
            engine = RoutineIntegrator(reader, self.integration.scope)
            self.ci = engine.validate_release(
                evidence, "codex/" + self.ref.workspace_id, candidate.code, result
            )
        finally:
            reader.close()
        if not request_measurement(self.integration, self.ref):
            return "installation_pending"
        return deploy(self, candidate)

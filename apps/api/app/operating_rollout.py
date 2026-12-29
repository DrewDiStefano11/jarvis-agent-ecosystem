"""External owner-side release runner. No model, HTTP or arbitrary command entry point."""

import re
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select

from app.db.models import AuditEventRow
from app.github_publication.reviewer_app import VerifiedReviewProof
from app.github_publication.transport import GitHubReader
from app.github_publication.validation_consumer import require_guard
from app.github_publication.windows_credential_reader import WindowsCredentialBroker
from app.operating_integration import StableCredential
from app.operating_release import _latest, merged_release, release_proof, request_measurement
from app.routine_deployment import (
    ISSUER,
    OPENED,
    DeploymentWindow,
    _check,
    deploy,
    require_idle,
)
from app.routine_integration import (
    RoutineIntegrator,
    _require_current_reviews,
    _require_fresh_reviews,
)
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


def _progress(session, closed, candidate):
    """Replay only this uninterrupted admission window, including the last observed owner."""
    invalid = "ROUTINE_RECOVERY_POINT_INVALID"
    _check(
        closed
        and closed.actor == ISSUER
        and closed.payload["payload"]["sha256"] == digest(candidate.model_dump(mode="json")),
        invalid,
    )
    owner = closed.payload["payload"].get("owner")
    _check(isinstance(owner, str) and owner, invalid)
    owners = {owner}
    phase = "closed"
    transitions = {
        "closed": ("backup_verified",),
        "backup_verified": ("stop_requested",),
        "stop_requested": ("stop_issued",),
        "stop_issued": ("switch_requested", "rollback_start_issued"),
        "switch_requested": (
            "start_requested",
            "rollback_switch_requested",
            "rollback_start_issued",
        ),
        "start_requested": ("start_issued", "rollback_switch_requested"),
        "start_issued": ("started",),
        "started": ("rollback_stop_issued",),
        "rollback_stop_issued": ("rollback_switch_requested",),
        "rollback_switch_requested": ("rollback_start_issued",),
        "rollback_start_issued": ("rollback_started",),
    }
    steps = session.scalars(
        select(AuditEventRow)
        .where(
            AuditEventRow.event_session_id == closed.event_session_id,
            AuditEventRow.sequence_number > closed.sequence_number,
            AuditEventRow.actor == ISSUER,
            AuditEventRow.event_type == STEP,
        )
        .order_by(AuditEventRow.sequence_number)
        .limit(len(transitions) + 1)
    )
    for step in steps:
        body = step.payload["payload"]
        _check(
            step.task_id == closed.task_id
            and body["policy_id"] == candidate.policy_id
            and body["revision"] == candidate.revision
            and body["phase"] in transitions.get(phase, ()),
            invalid,
        )
        phase, data = body["phase"], body["data"]
        if phase == "backup_verified":
            _check(re.fullmatch("[0-9a-f]{64}", data["sha256"]), invalid)
        elif phase in ("started", "rollback_started"):
            owner = data["owner"]
            _check(isinstance(owner, str) and owner and owner not in owners, invalid)
            owners.add(owner)
    return phase, owner


@dataclass(frozen=True)
class _ReleaseReview:
    """In-memory, one-use link from remote verification to the window transaction."""

    binding: str
    proofs: tuple[VerifiedReviewProof, ...]

    @staticmethod
    def subject(candidate, ci, evidence, result):
        return digest(
            [
                candidate.model_dump(mode="json"),
                ci,
                evidence,
                result.state,
                result.tree,
                result.risk,
                result.commit,
            ]
        )

    def check(self, host, candidate, evidence, result):
        _check(
            not host.window_initialized
            and self.binding == self.subject(candidate, host.ci, evidence, result)
            and len(self.proofs) == 1,
            "ROUTINE_RELEASE_CONFLICT",
        )
        _require_current_reviews(self.proofs)
        require_guard(host.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        _require_fresh_reviews([p.issued_at for p in self.proofs])


class WindowsRollout(WindowsServices):
    def __init__(self, integration, config, pins, ref, *, settlement_guard, status_client=None):
        from app.github_publication.status_channel import StatusClient

        super().__init__(config, pins)
        self._release_review = None
        self.settlement_guard = settlement_guard
        self.status_client = status_client
        if status_client is not None:
            _check(
                type(status_client) is StatusClient
                and status_client.target == integration.service.target
                and status_client.scope == integration.scope,
                "GITHUB_OBSERVER_HELD",
            )
            self.reader_credential = None
        else:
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
            active = self.window.active(session)
            if active is not None:
                self._recovery_binding(session, candidate)
                return active, None
            _check(self.ref is not None, "ROUTINE_RELEASE_CONFLICT")
            approval, _, _ = self._bound(session, candidate)
            return None, _result(self.auth, session, approval, candidate)

    def _recovery_binding(self, session, candidate):
        """Use only an active, locally claimed window and the installed recovery pins."""
        require_guard(self.integration.guard, "ROUTINE_INSTALLATION_CHANGED")
        self.auth.system(session)
        closed, active = self.window.record(session)
        _check(
            closed is not None
            and active == candidate
            and candidate.repository_id == self.pins.checkout.repository_id
            and digest(self.pins.model_dump(mode="json")) == self.fingerprint
            and closed.payload["payload"].get("recovery_scope_sha256") == self.fingerprint,
            "ROUTINE_RECOVERY_POINT_INVALID",
        )
        phase, owner = _progress(session, closed, candidate)
        return closed, phase, owner

    def _boundary(self):
        require_guard(
            self.integration.service.validation.boundary_guard, "ROUTINE_ISOLATION_UNCONFIRMED"
        )
        self.files()
        self.task()

    def recovery_guard(self, candidate):
        # Recovery is an independent protected service pin, never inferred from
        # the forward policy. It cannot waive emergency stop, changed recovery
        # enrollment or a conflicting maintenance window.
        self.task()
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        with self.leases.session_factory() as session:
            require_idle(session)
            _, phase, owner = self._recovery_binding(session, candidate)
            _check(
                self.pins.allow_application_recovery
                or phase in ("closed", "backup_verified", "stop_requested"),
                "ROUTINE_RECOVERY_UNAUTHORIZED",
            )
            return phase, owner

    def _remote(self, candidate, evidence, result, *, measuring=False, review_proofs=None):
        if self.status_client is not None:

            def current():
                require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
                _check(
                    self.status_client.target == self.integration.service.target
                    and self.status_client.scope == self.integration.scope,
                    "GITHUB_OBSERVER_HELD",
                )
                with self.leases.session_factory() as session:
                    require_idle(session)
                    _, now_evidence, now_result = self._bound(
                        session, candidate, fresh=not measuring
                    )
                    _check(
                        now_evidence == evidence and now_result == result,
                        "ROUTINE_RELEASE_CONFLICT",
                    )
                    expected = candidate if self.window_initialized else None
                    _check(self.window.active(session) == expected)

            if self.window_initialized:
                return self.status_client.main(candidate.revision, current)
            return self.status_client.release(
                "codex/" + self.ref.workspace_id,
                candidate,
                evidence,
                result,
                current,
                review_proofs=review_proofs,
            )

        reader = GitHubReader(self.integration.service.target, self.reader_credential)
        try:
            require_read_only(reader)
            if self.window_initialized:
                state = reader.base_details()
                _check(
                    state["protected"] is True and state["sha"] == candidate.revision,
                    "ROUTINE_MAIN_MOVED",
                )
                return None
            return RoutineIntegrator(reader, self.integration.scope).validate_release(
                evidence,
                "codex/" + self.ref.workspace_id,
                candidate.code,
                result,
                review_proofs=review_proofs,
            )
        finally:
            reader.close()

    def guard(self, candidate):
        self._release_review = None
        _check(self.pins.allow_application_recovery, "ROUTINE_RECOVERY_UNAUTHORIZED")
        self._boundary()
        with self.leases.session_factory() as session:
            require_idle(session)
            _, evidence, result = self._bound(session, candidate, fresh=True)
            _check(self.window.active(session) in (None, candidate))
        proofs = []
        binding = (
            None
            if self.window_initialized
            else _ReleaseReview.subject(candidate, self.ci, evidence, result)
        )
        passed = self._remote(candidate, evidence, result, review_proofs=proofs)
        if not self.window_initialized:
            _check(passed == self.ci, "ROUTINE_RELEASE_CI_CHANGED")
            self.checkout.fetch(candidate)
        # The remote checks can take time. Re-read local authority after I/O.
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        with self.leases.session_factory() as session:
            require_idle(session)
            _, evidence, result = self._bound(session, candidate, fresh=True)
            expected = candidate if self.window_initialized else None
            _check(self.window.active(session) == expected)
        if not self.window_initialized:
            review = _ReleaseReview(binding, tuple(set(proofs)))
            review.check(self, candidate, evidence, result)
            self._release_review = review

    def enter(self, candidate):
        # Local validation, checkout and health may have waited. Discard
        # the pass on every attempt, including a failed boundary or rollback.
        review = self._release_review
        self._release_review = None
        _check(type(review) is _ReleaseReview, "ROUTINE_AUTOMATED_REVIEW_REQUIRED")
        self._boundary()
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        with self.leases._write() as session:
            approval, evidence, result = self._bound(session, candidate, fresh=True)
            _check(_result(self.auth, session, approval, candidate) is None)
            _check(self.owned, "ROUTINE_SUPERVISOR_CHANGED")
            review.check(self, candidate, evidence, result)
            self.window.enter(
                session,
                candidate,
                approval.policy.task_id,
                owner=self.owned,
                recovery_scope=self.fingerprint,
            )
            # A refusal here rolls back the uncommitted maintenance event.
            _, evidence, result = self._bound(session, candidate, fresh=True)
            review.check(self, candidate, evidence, result)
        self.window_initialized = True
        self.leases.repository.refresh_event_cursor()

    def backup(self, candidate):
        with self.leases.session_factory() as session:
            self._bound(session, candidate, fresh=True)
            _check(self.window.active(session) == candidate)
        return deployment_backup(self.config, self.pins.checkout, candidate)

    def record(self, candidate, phase, data):
        with self.leases._write() as session:
            require_idle(session)
            closed, _, _ = self._recovery_binding(session, candidate)
            if phase.startswith("rollback_"):
                _check(self.pins.allow_application_recovery, "ROUTINE_RECOVERY_UNAUTHORIZED")
            elif phase != "started":
                self._bound(session, candidate, fresh=phase in ("stop_issued", "start_issued"))
            self.auth.emit(
                session,
                STEP,
                closed.task_id,
                ISSUER,
                {
                    "policy_id": candidate.policy_id,
                    "revision": candidate.revision,
                    "phase": phase,
                    "data": data,
                    "at": datetime.now(UTC).isoformat(),
                },
            )
            _progress(session, closed, candidate)
        self.leases.repository.refresh_event_cursor()

    def finish(self, candidate, status):
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        with self.leases._write() as session:
            closed, phase, owner = self._recovery_binding(session, candidate)
            if status == "deployed":
                self._bound(session, candidate, fresh=True)
            elif status == "rolled_back":
                _check(self.pins.allow_application_recovery, "ROUTINE_RECOVERY_UNAUTHORIZED")
            valid = {
                "deferred": ("closed", "backup_verified", "stop_requested"),
                "deployed": ("started",),
                "rolled_back": ("rollback_started",),
            }
            _check(
                phase in valid[status] and self.owned == owner,
                "ROUTINE_SUPERVISOR_CHANGED",
            )
            revision = candidate.revision if status == "deployed" else candidate.code.base_sha
            # The write fence excludes other admission. Re-sample local ownership
            # after all slow guards and probes, immediately before the open event.
            self.window.finish(
                session,
                candidate,
                closed.task_id,
                status,
                before_open=lambda: self.confirm(revision, probe=False),
            )
        self.leases.repository.refresh_event_cursor()

    def advance(self):
        self._release_review = None
        with self.leases.session_factory() as session:
            active = self.window.active(session)
            self.window_initialized = active is not None
            if active is not None:
                self._recovery_binding(session, active)
            elif self.ref is None:
                return None
        if active is not None:
            return deploy(self, active)
        with self.leases.session_factory() as session:
            approval, candidate, evidence, result = enrolled_release(
                self.integration, session, self.ref, self.fingerprint
            )
            terminal = _result(self.auth, session, approval, candidate)
            if terminal is None:
                require_idle(session)
        if terminal is not None:
            return deploy(self, candidate)
        # Do not schedule a heavy installation measurement for a pending CI run.
        require_guard(self.settlement_guard, "ROUTINE_PROTECTED_SETTLEMENT_REQUIRED")
        self.ci = self._remote(candidate, evidence, result, measuring=True)
        if not request_measurement(self.integration, self.ref):
            return "installation_pending"
        return deploy(self, candidate)

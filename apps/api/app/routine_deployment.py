"""Durable standing maintenance with a compatible application-only rollback."""

from datetime import UTC, datetime
from hashlib import sha256

from pydantic import Field
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow, TaskLeaseRow
from app.models.development_validation import CodeState, FileChange
from app.models.self_build import Commit, Contract, Identifier
from app.routine_changes import Risk, classify
from app.self_build.policy import digest

CLOSED = "routine_release.admission_closed"
OPENED = "routine_release.admission_reopened"
ISSUER = "protected-routine-deployer"


def _check(value, code="ROUTINE_MAINTENANCE_REQUIRED"):
    if not value:
        raise DomainError(code, "Routine application deployment cannot proceed.", 409)


class ApplicationRelease(Contract):
    policy_id: Identifier
    repository_id: int = Field(strict=True, gt=0)
    revision: Commit
    tree: Commit
    risk: Risk
    code: CodeState


def _latest(session):
    state = session.get(SystemStateRow, 1)
    _check(state is not None)
    return session.scalar(
        select(AuditEventRow)
        .where(
            AuditEventRow.event_session_id == state.event_session_id,
            AuditEventRow.event_type.in_((CLOSED, OPENED)),
            AuditEventRow.actor == ISSUER,
        )
        .order_by(AuditEventRow.sequence_number.desc())
        .limit(1)
    )


def admission_closed(session):
    latest = _latest(session)
    return latest is not None and latest.event_type == CLOSED


def require_idle(session):
    state = session.get(SystemStateRow, 1)
    _check(state is not None and not state.emergency_stop, "ROUTINE_STOPPED")
    # An expired lease also requires reconciliation before a rollout.
    _check(session.scalar(select(TaskLeaseRow.task_id).limit(1)) is None, "ROUTINE_TASKS_ACTIVE")


class DeploymentWindow:
    """Share the native SQLite write fence with task acquisition and scheduler admission."""

    def __init__(self, app):
        self.auth = app.state.operating_authorization

    @staticmethod
    def active(session):
        event = _latest(session)
        if event is None or event.event_type == OPENED:
            return None
        body = event.payload["payload"]
        release = ApplicationRelease.model_validate(body["release"])
        _check(body["sha256"] == digest(release.model_dump(mode="json")))
        return release

    def _write(self, session, kind, release, task_id, status):
        value = release.model_dump(mode="json")
        self.auth.emit(
            session,
            kind,
            task_id,
            ISSUER,
            {
                "release": value,
                "sha256": digest(value),
                "status": status,
                "policy_id": release.policy_id,
                "at": datetime.now(UTC).isoformat(),
            },
        )

    def enter(self, session, release, task_id):
        require_idle(session)
        _check(self.active(session) is None)
        self._write(session, CLOSED, release, task_id, "pending")

    def finish(self, session, release, task_id, status):
        require_idle(session)
        _check(
            status in {"deployed", "rolled_back", "deferred"} and self.active(session) == release
        )
        self._write(session, OPENED, release, task_id, status)


def _validate(host, candidate):
    changes = host.changes(candidate)
    risk = classify(changes, host.allowed_paths)
    _check(risk != Risk.HIGH and risk == candidate.risk, "ROUTINE_REVISION_DENIED")
    _check(
        candidate.code.base_sha != candidate.revision
        and candidate.code.head_sha != candidate.revision
    )
    measured = tuple(
        FileChange(
            path=item.path,
            before_hash=sha256(item.before).hexdigest(),
            after_hash=sha256(item.after).hexdigest(),
            before_mode=item.before_mode,
            after_mode=item.after_mode,
        )
        for item in sorted(changes, key=lambda item: item.path)
    )
    _check(measured == candidate.code.changes, "ROUTINE_VALIDATION_CHANGED")


def _recover(host, candidate):
    # Never restore a database or touch a different installation. stop() and
    # switch() must check the observed release and process identity themselves.
    previous = candidate.code.base_sha
    host.record(candidate, "rollback_requested", {})
    host.stop(candidate)
    host.switch(candidate, previous)
    host.start(previous)
    host.health(previous)
    host.finish(candidate, "rolled_back")
    return "rolled_back"


def deploy(host, candidate):
    """Run a single protected release. A crash never implies successful activation."""
    with host.exclusive():
        active, terminal = host.inspect(candidate)
        if active is not None:
            _check(active == candidate and terminal is None, "ROUTINE_RELEASE_CONFLICT")
            return _recover(host, candidate)
        if terminal is not None:
            _check(terminal in {"deployed", "rolled_back"})
            return terminal
        host.guard(candidate)
        _validate(host, candidate)
        host.health(candidate.code.base_sha)
        host.enter(candidate)
        try:
            backup_sha = host.backup(candidate)
            host.record(candidate, "backup_verified", {"sha256": backup_sha})
            host.guard(candidate)
            host.record(candidate, "stop_requested", {})
        except Exception:
            host.finish(candidate, "deferred")
            raise
        try:
            host.stop(candidate)
            host.guard(candidate)
            host.record(candidate, "switch_requested", {})
            host.switch(candidate, candidate.revision)
            host.record(candidate, "start_requested", {})
            host.start(candidate.revision)
            host.health(candidate.revision)
            host.guard(candidate)
            host.finish(candidate, "deployed")
        except Exception:
            # If the commit acknowledgement was lost, recover the durable verdict.
            active, terminal = host.inspect(candidate)
            if terminal is not None and active is None:
                _check(terminal in {"deployed", "rolled_back"})
                return terminal
            _check(active == candidate)
            return _recover(host, candidate)
        return "deployed"

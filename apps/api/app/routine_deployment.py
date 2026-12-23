"""Durable standing maintenance with a compatible application-only rollback."""

from datetime import UTC, datetime
from hashlib import sha256

from pydantic import Field
from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AuditEventRow, SystemStateRow, TaskLeaseRow
from app.models.development_validation import CodeState, FileChange
from app.models.self_build import Commit, Contract, Identifier
from app.repositories.process_slots import CapacityUnavailable, DurableProcessSlots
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
    # Simulator event sequence numbers are session-local. A release window
    # stays closed until a matching OPENED follows it in the same session.
    opened = (
        select(
            AuditEventRow.event_session_id,
            AuditEventRow.sequence_number,
            AuditEventRow.payload["payload"]["sha256"].as_string().label("release_hash"),
        )
        .where(AuditEventRow.actor == ISSUER, AuditEventRow.event_type == OPENED)
        .subquery()
    )
    closed = session.scalars(
        select(AuditEventRow)
        .where(
            AuditEventRow.event_type == CLOSED,
            AuditEventRow.actor == ISSUER,
            ~select(opened.c.sequence_number)
            .where(
                opened.c.event_session_id == AuditEventRow.event_session_id,
                opened.c.sequence_number > AuditEventRow.sequence_number,
                opened.c.release_hash == AuditEventRow.payload["payload"]["sha256"].as_string(),
            )
            .exists(),
        )
        .limit(2)
    ).all()
    _check(len(closed) <= 1, "ROUTINE_RELEASE_CONFLICT")
    return closed[0] if closed else None


def admission_closed(session):
    return _latest(session) is not None


def _require_settled(session):
    """Lease loss or a session reset cannot settle a native host operation."""
    from app.development_validation.planner import digest as journal_digest
    from app.models.native_delivery import NativeDeliveryEntry
    from app.models.validation_cleanup import ContainmentEntry
    from app.validation_journal.guest_boot import GuestBootClaim
    from app.validation_journal.native_delivery import NativeDeliveryJournal
    from app.validation_journal.reducer import ZERO_DIGEST

    boot = "development_validation.guest_boot_claim"
    delivery = "development_validation.native_delivery"
    containment = "development_validation.containment_entry"
    transitions = {
        "intent": {"claimed"},
        "claimed": {"observed", "reconciled", "uncertain"},
        "uncertain": {"reconciled"},
        "observed": set(),
        "reconciled": set(),
    }
    rows = session.scalars(
        select(AuditEventRow)
        .where(AuditEventRow.event_type.in_((boot, delivery, containment)))
        .order_by(AuditEventRow.event_session_id, AuditEventRow.sequence_number)
    )
    reason = "ROUTINE_NATIVE_SETTLEMENT_REQUIRED"
    latest, boots, mounted = {}, {}, {}
    try:
        for row in rows:
            body = row.payload["payload"]
            if row.event_type == boot:
                claim = GuestBootClaim.model_validate(body["claim"])
                key = row.event_session_id, claim.stop_approval_id
                _check(key not in boots, reason)
                boots[key] = claim
                continue
            media = row.event_type == delivery
            contract = NativeDeliveryEntry if media else ContainmentEntry
            entry = contract.model_validate(body["entry"])
            key = row.event_session_id, row.task_id, row.actor, row.event_type, entry.effect_id
            previous = latest.get(key)
            _check(
                entry.effect_id == body["effectId"]
                and entry.timestamp <= datetime.now(UTC)
                and entry.entry_digest
                == journal_digest(entry.model_dump(mode="json", exclude={"entry_digest"}))
                and entry.sequence == (previous.sequence + 1 if previous else 1)
                and entry.previous_digest == (previous.entry_digest if previous else ZERO_DIGEST)
                and (
                    entry.kind in transitions[previous.kind] if previous else entry.kind == "intent"
                ),
                reason,
            )
            latest[key] = entry
            if media:
                if entry.intent:
                    intent = entry.intent
                    _check(
                        intent.effect_id == entry.effect_id
                        and intent.effect_id
                        == "delivery-"
                        + journal_digest(intent.model_dump(mode="json", exclude={"effect_id"}))[:40]
                        and intent.registration.owner.task_id == row.task_id,
                        reason,
                    )
                    if intent.operation == "attach_media":
                        detach = NativeDeliveryJournal.detach_intent(intent)
                        mounted[key[:-1] + (detach.effect_id,)] = key, detach
                    else:
                        attached_key, expected = mounted.pop(key)
                        _check(
                            expected == intent
                            and latest[attached_key].kind in {"observed", "reconciled"},
                            reason,
                        )
                continue
            _check(
                entry.effect_id
                == "containment-" + journal_digest(["owned-vm-stop-v1", entry.plan_hash])[:40],
                reason,
            )
            if previous:
                _check(
                    (entry.approval_id, entry.plan_hash)
                    == (previous.approval_id, previous.plan_hash),
                    reason,
                )
            if entry.observation:
                _check(entry.observation.state == "off", reason)
                claim = boots.pop((row.event_session_id, entry.approval_id), None)
                if claim:
                    _check(
                        entry.observation.binding.vm_id == claim.vm_id
                        and entry.observation.binding.capsule_digest == claim.capsule_digest,
                        reason,
                    )
    except (ValueError, TypeError, KeyError):
        _check(False, reason)
    _check(
        not boots
        and not mounted
        and all(entry.kind in {"observed", "reconciled"} for entry in latest.values()),
        reason,
    )


def require_idle(session):
    state = session.get(SystemStateRow, 1)
    _check(state is not None and not state.emergency_stop, "ROUTINE_STOPPED")
    # An expired lease also requires reconciliation before a rollout.
    _check(session.scalar(select(TaskLeaseRow.task_id).limit(1)) is None, "ROUTINE_TASKS_ACTIVE")
    _require_settled(session)
    # Reuse the PID + process creation-time check, including expired claims.
    now = datetime.now(UTC)
    for command, prefix in (
        ("github.publication.capacity", "github-publication-slot-"),
        ("github.observation.capacity", "github-observation-slot-"),
        ("model.inference.capacity", "model-inference-slot-"),
        ("self_build.git.creation.capacity", "git-creation-slot-"),
    ):
        slots = DurableProcessSlots(None, command=command, prefix=prefix, maximum=1024)
        try:
            _check(not slots.occupied_in_session(session, now), "ROUTINE_PROCESS_ACTIVE")
        except CapacityUnavailable:
            _check(False, "ROUTINE_CAPACITY_UNKNOWN")


class DeploymentWindow:
    """Share the native SQLite write fence with task acquisition and scheduler admission."""

    def __init__(self, app):
        self.auth = app.state.operating_authorization

    @staticmethod
    def active(session):
        _, release = DeploymentWindow.record(session)
        return release

    @staticmethod
    def record(session):
        event = _latest(session)
        if event is None:
            return None, None
        body = event.payload["payload"]
        release = ApplicationRelease.model_validate(body["release"])
        _check(body["sha256"] == digest(release.model_dump(mode="json")))
        return event, release

    def _write(self, session, kind, release, task_id, status, owner=None, recovery_scope=None):
        value = release.model_dump(mode="json")
        self.auth.emit(
            session,
            kind,
            task_id,
            ISSUER,
            {
                "release": value,
                **({"owner": owner} if owner else {}),
                **({"recovery_scope_sha256": recovery_scope} if recovery_scope else {}),
                "sha256": digest(value),
                "status": status,
                "policy_id": release.policy_id,
                "at": datetime.now(UTC).isoformat(),
            },
        )

    def enter(self, session, release, task_id, *, owner=None, recovery_scope=None):
        require_idle(session)
        _check(self.active(session) is None)
        self._write(session, CLOSED, release, task_id, "pending", owner, recovery_scope)

    def finish(self, session, release, task_id, status, *, before_open=None):
        require_idle(session)
        _check(
            status in {"deployed", "rolled_back", "deferred"} and self.active(session) == release
        )
        if before_open is not None:
            before_open()
        self._write(session, OPENED, release, task_id, status)


def _validate(host, candidate):
    changes = host.changes(candidate)
    risk = classify(changes, host.allowed_paths)
    _check(risk != Risk.HIGH and risk == candidate.risk, "ROUTINE_REVISION_DENIED")
    _check(risk == Risk.LOW, "ROUTINE_DOMAIN_VALIDATION_REQUIRED")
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


def _start(host, candidate, *, rollback):
    revision = candidate.code.base_sha if rollback else candidate.revision
    guard = host.recovery_guard if rollback else host.guard
    prefix = "rollback_" if rollback else ""

    def issue():
        guard(candidate)
        # If the scheduler accepted a request but we never durably observed
        # the instance, a later caller must neither repeat nor adopt it.
        host.record(candidate, prefix + "start_issued", {})

    host.start(revision, before_effect=issue)
    host.health(
        revision,
        observed=lambda owner: host.record(candidate, prefix + "started", {"owner": owner}),
    )


def _accept(host, candidate, verdict):
    revision = candidate.revision if verdict == "deployed" else candidate.code.base_sha
    host.confirm(revision)
    host.finish(candidate, verdict)
    return verdict


def _recover(host, candidate):
    previous = candidate.code.base_sha
    phase, owner = host.recovery_guard(candidate)
    # A request with no observation cannot identify a new running owner.
    _check(phase not in ("start_issued", "rollback_start_issued"), "ROUTINE_START_UNCERTAIN")
    revision, running = host.reconcile(candidate, owner)
    if phase in ("closed", "backup_verified", "stop_requested"):
        _check(running and revision == previous, "ROUTINE_SUPERVISOR_CHANGED")
        # No stop was issued. Preserve the original process and defer.
        return _accept(host, candidate, "deferred")
    if phase == "rollback_started":
        _check(running and revision == previous, "ROUTINE_SUPERVISOR_CHANGED")
        return _accept(host, candidate, "rolled_back")
    if phase == "started":
        _check(running and revision == candidate.revision, "ROUTINE_SUPERVISOR_CHANGED")

        def issue_stop():
            host.recovery_guard(candidate)
            host.record(candidate, "rollback_stop_issued", {})

        host.stop(candidate, before_effect=issue_stop)
        phase = "rollback_stop_issued"
    else:
        _check(not running, "ROUTINE_STOP_UNCONFIRMED")
    allowed = {
        "stop_issued": (previous,),
        "switch_requested": (previous, candidate.revision),
        "start_requested": (candidate.revision,),
        "rollback_stop_issued": (candidate.revision,),
        "rollback_switch_requested": (previous, candidate.revision),
    }
    _check(revision in allowed.get(phase, ()), "ROUTINE_RELEASE_CONFLICT")
    if revision != previous:
        if phase != "rollback_switch_requested":
            host.record(candidate, "rollback_switch_requested", {})
        host.recovery_guard(candidate)
        host.switch(candidate, previous, before_effect=lambda: host.recovery_guard(candidate))
    host.recovery_guard(candidate)
    _start(host, candidate, rollback=True)
    host.recovery_guard(candidate)
    return _accept(host, candidate, "rolled_back")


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
            host.record(candidate, "stop_requested", {})
        except Exception:
            _accept(host, candidate, "deferred")
            raise
        try:
            host.guard(candidate)

            def issue_stop():
                host.guard(candidate)
                host.record(candidate, "stop_issued", {})

            host.stop(candidate, before_effect=issue_stop)
            host.record(candidate, "switch_requested", {})
            host.guard(candidate)
            host.switch(candidate, candidate.revision, before_effect=lambda: host.guard(candidate))
            host.record(candidate, "start_requested", {})
            host.guard(candidate)
            _start(host, candidate, rollback=False)
            host.guard(candidate)
            return _accept(host, candidate, "deployed")
        except Exception:
            # If the commit acknowledgement was lost, recover the durable verdict.
            active, terminal = host.inspect(candidate)
            if terminal is not None and active is None:
                _check(terminal in {"deployed", "rolled_back"})
                return terminal
            _check(active == candidate)
            return _recover(host, candidate)

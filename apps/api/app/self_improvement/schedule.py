"""Bounded advisory cycles; native idempotency and backlog own admission/recovery."""

import asyncio
from contextvars import ContextVar, copy_context
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event
from types import SimpleNamespace

from sqlalchemy import exists, or_, select, text
from sqlalchemy.orm import aliased

from app.core.errors import DomainError
from app.db.models import IdempotencyRecordRow, SystemStateRow
from app.models.improvement_backlog import SelectImprovementRequest
from app.models.improvement_schedule import (
    ImprovementAdmissionCapacity,
    ImprovementScheduleCapture,
    ImprovementSchedulePolicy,
    ImprovementScheduleRefill,
    ImprovementScheduleRefillIntent,
    ImprovementScheduleResult,
    ImprovementScheduleStatus,
)
from app.repositories.sqlalchemy import IdempotencyResult
from app.self_improvement.backlog_service import ImprovementBacklogService
from app.self_improvement.engine import digest
from app.self_improvement.repository import ImprovementRecordRow
from app.self_improvement.runtime import RuntimeHistorySource
from app.self_improvement.service import ImprovementService
from app.services.host_resources import sample_host_resources

CAPTURE = "schedule_capture"
RESULT = "schedule_result"
CAPACITY_BLOCKERS = {
    "IMPROVEMENT_SCHEDULE_WORK_ACTIVE",
    "IMPROVEMENT_SCHEDULE_DRAFT_CAPACITY_BUSY",
}
REFILL = "schedule_refill"
REFILL_INTENT = "refill_intent"
COMMAND = "improvement.schedule"
# Changes to capture, analysis, authority or native admission invalidate policy identity.
POLICY_SOURCES = (
    "self_improvement/schedule.py",
    "self_improvement/local_authority.py",
    "repositories/task_leases.py",
    "agent_runtime/authorization.py",
    "agent_runtime/service.py",
    "self_improvement/scheduled_planning.py",
    "model_qualification/scheduled_routing.py",
    "provider_configuration/standing.py",
    "models/improvement_schedule.py",
    "autonomous_worker/service.py",
    "autonomous_worker/repository.py",
    "services/execution_budget.py",
    "self_improvement/service.py",
    "self_improvement/repository.py",
    "self_improvement/runtime.py",
    "self_improvement/adapters.py",
    "self_improvement/engine.py",
    "models/self_improvement.py",
    "self_improvement/backlog_service.py",
    "self_improvement/backlog_repository.py",
    "self_improvement/draft_capacity.py",
    "self_improvement/backlog_selection.py",
    "development_agent/native_queue.py",
    "identity/service.py",
    "repositories/sqlalchemy.py",
    "services/host_resources.py",
    "models/host_resources.py",
)


def policy_digest(policy):
    root = Path(__file__).resolve().parents[1]
    return digest(
        [
            policy.model_dump(mode="json"),
            {name: digest((root / name).read_text(encoding="utf-8")) for name in POLICY_SOURCES},
        ]
    )


def resources_available(directory):
    """Read-only, bounded sample. Unknown resource state fails closed."""
    return sample_host_resources(directory).status == "available"


_STOP: ContextVar[Event | None] = ContextVar("schedule_stop", default=None)


def require_scheduling():
    stopped = _STOP.get()
    if stopped is not None and stopped.is_set():
        raise DomainError("IMPROVEMENT_SCHEDULE_STOPPING", "Scheduling is stopping.", 409)


async def schedule_stage(operation, /, *args, **kwargs):
    """Run a blocking phase with its own sessions and drain it before releasing claims.

    Keep broker emission, API cache updates and asynchronous provider calls on
    their owning loop. Cancellation cannot interrupt a native thread. Notify
    its write guards, then wait even across repeated shutdown requests.
    """
    stopped = Event()

    def work():
        token = _STOP.set(stopped)
        try:
            require_scheduling()
            return operation(*args, **kwargs)
        finally:
            _STOP.reset(token)

    # A separate asyncio Task can be cancelled by a global shutdown sweep
    # even through shield, while the underlying worker is still writing.
    pending = asyncio.get_running_loop().run_in_executor(None, copy_context().run, work)
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        stopped.set()
        while not pending.done():
            try:
                await asyncio.shield(pending)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not pending.cancelled():
            pending.exception()  # observe a guard refusal, retain caller cancellation
        raise


class ImprovementScheduler:
    def __init__(
        self, repository, broker, identity, policy, *, source_factory=None, resources=None
    ):
        self.repository, self.identity, self.policy = repository, identity, policy
        self.sessions = repository.session_factory
        self.backlog = ImprovementBacklogService(repository, broker, identity)
        self.analyzer = ImprovementService(self.sessions)
        self.source_factory = source_factory or (
            lambda start, end: RuntimeHistorySource(self.sessions, start, end)
        )
        self.resources = resources or (lambda: False)

    def _current_policy(self, expected):
        require_scheduling()
        policy = ImprovementSchedulePolicy.model_validate_json(self.policy.model_dump_json())
        if not policy.enabled or policy_digest(policy) != expected:
            raise DomainError("IMPROVEMENT_SCHEDULE_CHANGED", "Scheduled policy changed.", 409)
        return policy

    def _record_admission(self, session, task):
        if self.policy.local_runtime_assignment_id:
            from app.self_improvement.local_authority import record_admission

            record_admission(session, self.identity, self.policy, task)

    def _final_authorize(self, session, expected, claim):
        # Recheck live authority after bounded reads under the same writer
        # lock. Do not count this transaction's own admission a second time.
        self._live(session, self._current_policy(expected), claim)

    def authorize(self, session, expected, *, claim=None, admission=False):
        policy = self._current_policy(expected)
        self._live(session, policy, claim)
        if not self.resources():
            raise DomainError(
                "IMPROVEMENT_SCHEDULE_RESOURCE_BUSY",
                "Scheduled resource budget is unavailable.",
                409,
            )
        require_scheduling()
        if self.policy != policy:
            raise DomainError("IMPROVEMENT_SCHEDULE_CHANGED", "Scheduled policy changed.", 409)
        if admission:
            capacity = self.admission_capacity(session)
            if capacity.blocker == "draft_limit":
                raise DomainError(
                    "IMPROVEMENT_SCHEDULE_DRAFT_CAPACITY_BUSY",
                    "The review-pending native draft limit is reached.",
                    409,
                )
            if capacity.blocker == "work_limit":
                raise DomainError(
                    "IMPROVEMENT_SCHEDULE_WORK_ACTIVE",
                    "The configured active improvement task limit is reached.",
                    409,
                )

        # Resource probes and draft-capacity scans can wait well past a
        # wall-clock grant or claim even while SQLite serializes writers.
        self._live(session, policy, claim)

    def _live(self, session, policy, claim):
        require_scheduling()
        state = session.get(SystemStateRow, 1)
        if state is None or state.emergency_stop:
            raise DomainError("EMERGENCY_STOP_ACTIVE", "Scheduling is stopped.", 423)
        from app.routine_deployment import admission_closed

        if admission_closed(session):
            raise DomainError(
                "ROUTINE_DEPLOYMENT_ACTIVE", "Scheduling is paused for deployment.", 409
            )
        decision = self.identity.check_resource_access(
            policy.actor_id,
            "administrative_function",
            "improvement_schedule",
            "analyze_improvement",
            session=session,
        )
        if not decision.allowed:
            raise DomainError(
                "IMPROVEMENT_SCHEDULE_PERMISSION_DENIED", "Scheduled analysis is denied.", 403
            )
        if claim:
            key, expiration = claim
            row = session.scalar(
                select(IdempotencyRecordRow).where(
                    IdempotencyRecordRow.idempotency_key == key,
                    IdempotencyRecordRow.command_type == COMMAND,
                    IdempotencyRecordRow.response_status == 0,
                    IdempotencyRecordRow.expiration_at == expiration,
                    IdempotencyRecordRow.expiration_at > datetime.now(UTC),
                )
            )
            if row is None or expiration <= datetime.now(UTC):
                raise DomainError(
                    "IMPROVEMENT_SCHEDULE_LEASE_LOST",
                    "Scheduled cycle no longer owns its claim.",
                    409,
                )
        if self.policy != policy:
            raise DomainError("IMPROVEMENT_SCHEDULE_CHANGED", "Scheduled policy changed.", 409)
        require_scheduling()

    def admission_capacity(self, session):
        draft_limit = self.policy.maximum_review_pending_drafts
        if draft_limit:
            count, pending = self.backlog.backlog.draft_aware_capacity(session)
        else:
            count, _ = self.backlog.backlog.active_scopes_in_session(session)
            pending = None
        holds_full = False
        if self.policy.local_runtime_assignment_id:
            from app.self_improvement.local_authority import MAX_PARKED, parked

            held = parked(session, self.identity, self.policy)
            count -= held
            # A new plan can itself pause or be denied. Reserve room for it
            # before admission, even if no plan is currently executing.
            holds_full = held >= MAX_PARKED
        blocker = None
        if pending is not None and pending >= draft_limit:
            blocker = "draft_limit"
        elif holds_full or count >= self.policy.maximum_active_tasks:
            blocker = "work_limit"
        return ImprovementAdmissionCapacity(
            work_slots_used=count, drafts_pending_review=pending, blocker=blocker
        )

    def _check(self, expected, **kwargs):
        with self.sessions() as session:
            self.authorize(session, expected, **kwargs)

    def _capture(self, now, expected):
        # Recover one oldest incomplete cycle for this exact policy before opening
        # a new window. Completed historical windows are never caught up in bulk.
        result = aliased(ImprovementRecordRow)
        intent, refill = aliased(ImprovementRecordRow), aliased(ImprovementRecordRow)
        unfinished_refill = exists(
            select(intent.id).where(
                intent.kind == REFILL_INTENT,
                intent.baseline_id == ImprovementRecordRow.id,
                ~exists(
                    select(refill.id)
                    .where(
                        refill.kind == REFILL,
                        refill.baseline_id == ImprovementRecordRow.id,
                        refill.payload["ordinal"].as_integer()
                        == intent.payload["ordinal"].as_integer(),
                    )
                    .correlate(ImprovementRecordRow, intent)
                ),
            )
        )
        with self.sessions() as session:
            pending = session.scalar(
                select(ImprovementRecordRow)
                .where(
                    ImprovementRecordRow.kind == CAPTURE,
                    ImprovementRecordRow.baseline_id == expected,
                    or_(
                        unfinished_refill,
                        ~exists(
                            select(result.id).where(
                                result.kind == RESULT, result.baseline_id == ImprovementRecordRow.id
                            )
                        ),
                    ),
                )
                .order_by(ImprovementRecordRow.created_at, ImprovementRecordRow.id)
                .limit(1)
            )
            if pending:
                return ImprovementScheduleCapture.model_validate(pending.payload)
        epoch = int(now.timestamp()) // self.policy.interval_seconds * self.policy.interval_seconds
        capture_id = digest(["improvement-schedule-v1", expected, epoch])
        with self.sessions() as session:
            stored = session.get(ImprovementRecordRow, capture_id)
            if stored:
                if stored.kind != CAPTURE or stored.baseline_id != expected:
                    raise ValueError("schedule record identity conflict")
                return ImprovementScheduleCapture.model_validate(stored.payload)
        end = datetime.fromtimestamp(epoch, UTC)
        provenance, observations = self.source_factory(
            end - timedelta(seconds=self.policy.lookback_seconds), end
        ).collect()
        capture = ImprovementScheduleCapture(
            id=capture_id,
            policy_digest=expected,
            window_end=end,
            provenance=provenance,
            observations=tuple(observations),
            snapshot_digest=digest(
                [
                    provenance.model_dump(mode="json"),
                    [item.model_dump(mode="json") for item in observations],
                ]
            ),
        )
        # The first committed capture wins if two processes observed changing rows.
        # A later process must replay that snapshot, not overwrite it.
        from sqlalchemy.exc import IntegrityError

        try:
            with self.sessions() as session, session.begin():
                session.execute(text("BEGIN IMMEDIATE"))
                self.authorize(session, expected)
                session.add(
                    ImprovementRecordRow(
                        id=capture.id,
                        kind=CAPTURE,
                        baseline_id=expected,
                        created_at=now,
                        payload=capture.model_dump(mode="json"),
                    )
                )
        except IntegrityError:
            with self.sessions() as session:
                row = session.get(ImprovementRecordRow, capture.id)
                if row is None or row.kind != CAPTURE or row.baseline_id != expected:
                    raise
                capture = ImprovementScheduleCapture.model_validate(row.payload)
        return capture

    def _available_capture(self, now):
        self.backlog.backlog.assert_supported()
        expected = policy_digest(self.policy)
        if not self.resources():
            return None
        self._check(expected)
        return expected, self._capture(now, expected)

    async def tick(self, now=None):
        if not self.policy.enabled:
            return None
        now = now or datetime.now(UTC)
        if now.tzinfo is None:
            raise ValueError("schedule clock requires a timezone")
        available = await schedule_stage(self._available_capture, now)
        if available is None:
            return None
        expected, capture = available
        key = "improvement-schedule-" + capture.id
        payload = {"capture_id": capture.id, "snapshot_digest": capture.snapshot_digest}
        claim = self.repository.idempotency_claim(key, COMMAND, payload)
        if claim.response:
            original = ImprovementScheduleResult.model_validate(claim.response[1]["data"])
            return await self.refill(capture, original, expected)
        assert claim.owned and claim.lease_expires_at is not None
        fence = (key, claim.lease_expires_at)
        try:
            scheduler = self

            class FrozenSource:
                def collect(self):
                    return capture.provenance, capture.observations

            analysis = await schedule_stage(
                self.analyzer.analyze,
                [FrozenSource()],
                repo_sha=self.policy.repo_sha,
                configuration_fingerprint=self.policy.configuration_fingerprint,
                safety_fingerprint=self.policy.safety_fingerprint,
                authorize=lambda session: scheduler.authorize(session, expected, claim=fence),
            )
            outcome, task_id = "analyzed", None
            if self.policy.auto_admit:
                try:
                    await schedule_stage(self._check, expected, claim=fence)
                    selected = await self.backlog.select(
                        SimpleNamespace(actor_id=self.policy.actor_id),
                        SelectImprovementRequest(baseline_ids=(analysis.baseline.id,)),
                        capture.id,
                        on_admission=self._record_admission,
                        additional_authorize=lambda session: scheduler.authorize(
                            session, expected, claim=fence, admission=True
                        ),
                        final_authorize=lambda session: self._final_authorize(
                            session, expected, fence
                        ),
                    )
                    outcome = "selected" if selected.entry else selected.outcome
                    task_id = selected.entry.task_id if selected.entry else None
                except DomainError as error:
                    if error.code not in CAPACITY_BLOCKERS:
                        raise
                    outcome = "blocked"
            completed = ImprovementScheduleResult(
                capture_id=capture.id,
                baseline_id=analysis.baseline.id,
                outcome=outcome,
                task_id=task_id,
            )

            def commit(session):
                scheduler.authorize(session, expected, claim=fence)
                session.add(
                    ImprovementRecordRow(
                        id=digest(["improvement-schedule-result-v1", capture.id]),
                        kind=RESULT,
                        baseline_id=capture.id,
                        created_at=now,
                        payload=completed.model_dump(mode="json"),
                    )
                )

            self.repository.complete_idempotency(
                IdempotencyResult(
                    key=key,
                    command=COMMAND,
                    payload=payload,
                    status=200,
                    body={"data": completed.model_dump(mode="json")},
                    lease_expires_at=claim.lease_expires_at,
                ),
                authorize=commit,
            )
            return completed
        finally:
            self.repository.idempotency_abandon(key, COMMAND, claim.lease_expires_at)

    @staticmethod
    def refill_id(capture_id, ordinal):
        return digest(["improvement-schedule-refill-v1", capture_id, ordinal])

    def refill_intent(self, session, capture, original, ordinal):
        row = session.get(
            ImprovementRecordRow, digest(["schedule-refill-intent-v1", capture.id, ordinal])
        )
        if row is None:
            return None
        value = ImprovementScheduleRefillIntent.model_validate(row.payload)
        if (
            row.kind != REFILL_INTENT
            or row.baseline_id != capture.id
            or value.capture_id != capture.id
            or value.baseline_id != original.baseline_id
            or value.ordinal != ordinal
            or ordinal > self.policy.maximum_admissions_per_cycle
        ):
            raise ValueError("Scheduled refill intent differs")
        return value

    def validate_refill(self, session, value, capture, original, *, stored=True):
        if (
            value.capture_id != capture.id
            or value.baseline_id != original.baseline_id
            or not 1 <= value.ordinal <= self.policy.maximum_admissions_per_cycle
        ):
            raise ValueError("Scheduled refill lineage differs")
        if self.refill_intent(session, capture, original, value.ordinal) is None:
            raise ValueError("Scheduled refill intent missing")
        if stored:
            row = session.get(ImprovementRecordRow, self.refill_id(capture.id, value.ordinal))
            if (
                row is None
                or row.kind != REFILL
                or row.baseline_id != capture.id
                or row.payload != value.model_dump(mode="json")
            ):
                raise ValueError("Scheduled refill record differs")
        entry = value.selection.entry
        if entry is not None:
            row = session.get(ImprovementRecordRow, entry.id)
            if (
                entry.baseline_id != original.baseline_id
                or entry.selected_by != self.policy.actor_id
                or row is None
                or row.kind != "backlog_entry"
                or row.baseline_id != entry.baseline_id
                or row.payload != entry.model_dump(mode="json")
            ):
                raise ValueError("Scheduled refill task lineage differs")
        return value

    def refill_history(self, session, capture, original):
        if original.capture_id != capture.id:
            raise ValueError("Scheduled cycle result differs")
        row = session.get(
            ImprovementRecordRow, digest(["improvement-schedule-result-v1", capture.id])
        )
        if (
            row is None
            or row.kind != RESULT
            or row.baseline_id != capture.id
            or row.payload != original.model_dump(mode="json")
        ):
            raise ValueError("Scheduled cycle record differs")
        rows = session.scalars(
            select(ImprovementRecordRow)
            .where(
                ImprovementRecordRow.kind == REFILL, ImprovementRecordRow.baseline_id == capture.id
            )
            .order_by(ImprovementRecordRow.payload["ordinal"].as_integer())
            .limit(33)
        ).all()
        if len(rows) > 32:
            raise ValueError("Scheduled refill bound exceeded")
        values = tuple(
            self.validate_refill(
                session, ImprovementScheduleRefill.model_validate(row.payload), capture, original
            )
            for row in rows
        )
        first = 2 if original.task_id else 1
        if [value.ordinal for value in values] != list(range(first, first + len(values))):
            raise ValueError("Scheduled refill sequence differs")
        return values

    @staticmethod
    def refill_result(value):
        entry = value.selection.entry
        return ImprovementScheduleResult(
            capture_id=value.capture_id,
            baseline_id=value.baseline_id,
            outcome="selected" if entry else value.selection.outcome,
            task_id=entry.task_id if entry else None,
        )

    def _refill_if_available(self, capture, original, ordinal, expected, fence):
        with self.sessions() as session:
            intent = self.refill_intent(session, capture, original, ordinal)
        if intent is None:
            value = ImprovementScheduleRefillIntent(
                capture_id=capture.id, baseline_id=original.baseline_id, ordinal=ordinal
            )
            self.analyzer.repository._append(
                digest(["schedule-refill-intent-v1", capture.id, ordinal]),
                REFILL_INTENT,
                capture.id,
                value.model_dump(mode="json"),
                authorize=lambda session: self.authorize(
                    session, expected, claim=fence, admission=True
                ),
            )

    async def refill(self, capture, original, expected):
        if not self.policy.auto_admit or self.policy.maximum_admissions_per_cycle == 1:
            return original
        with self.sessions() as session:
            history = self.refill_history(session, capture, original)
        latest = self.refill_result(history[-1]) if history else original
        ordinal = (1 if original.task_id else 0) + len(history) + 1
        if ordinal > self.policy.maximum_admissions_per_cycle or (
            history and history[-1].selection.entry is None
        ):
            return latest
        key = "improvement-schedule-refill-" + self.refill_id(capture.id, ordinal)
        payload = {
            "capture_id": capture.id,
            "baseline_id": original.baseline_id,
            "ordinal": ordinal,
        }
        claim = self.repository.idempotency_claim(key, COMMAND, payload)
        if claim.response:
            value = ImprovementScheduleRefill.model_validate(claim.response[1]["data"])
            with self.sessions() as session:
                self.validate_refill(session, value, capture, original)
            return self.refill_result(value)
        assert claim.owned and claim.lease_expires_at is not None
        fence = key, claim.lease_expires_at
        try:
            await schedule_stage(self._check, expected, claim=fence)
            try:
                await schedule_stage(
                    self._refill_if_available, capture, original, ordinal, expected, fence
                )
                selection = await self.backlog.select(
                    SimpleNamespace(actor_id=self.policy.actor_id),
                    SelectImprovementRequest(baseline_ids=(original.baseline_id,)),
                    key,
                    additional_authorize=lambda session: self.authorize(
                        session, expected, claim=fence, admission=True
                    ),
                    final_authorize=lambda session: self._final_authorize(session, expected, fence),
                )
            except DomainError as error:
                if error.code not in CAPACITY_BLOCKERS:
                    raise
                return latest
            value = ImprovementScheduleRefill(
                capture_id=capture.id,
                baseline_id=original.baseline_id,
                ordinal=ordinal,
                selection=selection,
            )

            def commit(session):
                self.authorize(session, expected, claim=fence)
                current = self.refill_history(session, capture, original)
                if len(current) != len(history):
                    raise ValueError("Scheduled refill history changed")
                self.validate_refill(session, value, capture, original, stored=False)
                self._final_authorize(session, expected, fence)
                session.add(
                    ImprovementRecordRow(
                        id=self.refill_id(capture.id, ordinal),
                        kind=REFILL,
                        baseline_id=capture.id,
                        created_at=datetime.now(UTC),
                        payload=value.model_dump(mode="json"),
                    )
                )

            self.repository.complete_idempotency(
                IdempotencyResult(
                    key=key,
                    command=COMMAND,
                    payload=payload,
                    status=200,
                    body={"data": value.model_dump(mode="json")},
                    lease_expires_at=claim.lease_expires_at,
                ),
                authorize=commit,
            )
            return self.refill_result(value)
        finally:
            self.repository.idempotency_abandon(key, COMMAND, claim.lease_expires_at)

    def status(self, actor_id):
        capture, completed, refills, pending_refill = None, None, (), None
        with self.sessions() as session:
            # sqlite3 legacy mode does not start a transaction for SELECT.
            # Authorize inside the same snapshot as capacity and refill
            # history. A read denial must not expose later admissions.
            if session.get_bind().dialect.name == "sqlite":
                session.execute(text("BEGIN"))
            decision = self.identity.check_resource_access(
                actor_id,
                "administrative_function",
                "improvement_schedule",
                "read_improvement",
                session=session,
            )
            if not decision.allowed:
                raise DomainError(
                    "IMPROVEMENT_SCHEDULE_PERMISSION_DENIED",
                    "Scheduled evidence read is denied.",
                    403,
                )
            expected = policy_digest(self.policy)
            capacity = (
                self.admission_capacity(session)
                if self.policy.enabled and self.policy.auto_admit
                else None
            )
            row = session.scalar(
                select(ImprovementRecordRow)
                .where(
                    ImprovementRecordRow.kind == CAPTURE,
                    ImprovementRecordRow.baseline_id == expected,
                )
                .order_by(ImprovementRecordRow.created_at.desc(), ImprovementRecordRow.id)
                .limit(1)
            )
            if row:
                capture = ImprovementScheduleCapture.model_validate(row.payload)
                result = session.get(
                    ImprovementRecordRow, digest(["improvement-schedule-result-v1", capture.id])
                )
                if result:
                    if result.kind != RESULT or result.baseline_id != capture.id:
                        raise ValueError("schedule result identity conflicts")
                    completed = ImprovementScheduleResult.model_validate(result.payload)
                    refills = self.refill_history(session, capture, completed)
                    pending_refill = self.refill_intent(
                        session,
                        capture,
                        completed,
                        (1 if completed.task_id else 0) + len(refills) + 1,
                    )
        return ImprovementScheduleStatus(
            enabled=self.policy.enabled,
            auto_admit=self.policy.auto_admit,
            queue_planning=self.policy.queue_planning,
            interval_seconds=self.policy.interval_seconds,
            capture_id=capture.id if capture else None,
            window_end=capture.window_end if capture else None,
            result=completed,
            maximum_admissions_per_cycle=self.policy.maximum_admissions_per_cycle,
            maximum_active_tasks=self.policy.maximum_active_tasks,
            maximum_review_pending_drafts=self.policy.maximum_review_pending_drafts,
            refills=refills,
            pending_refill=pending_refill,
            admission_capacity=capacity,
        )

    def records(self):
        """Bounded internal inspection; public reads require separate operator auth."""
        with self.sessions() as session:
            return [
                row.payload
                for row in session.scalars(
                    select(ImprovementRecordRow)
                    .where(ImprovementRecordRow.kind.in_((CAPTURE, RESULT, REFILL, REFILL_INTENT)))
                    .order_by(ImprovementRecordRow.created_at, ImprovementRecordRow.id)
                    .limit(100)
                )
            ]

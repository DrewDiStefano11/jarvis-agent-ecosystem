"""Fenced validation journal over existing audit/outbox and runtime checkpoints.

This service has no runner and is not exposed on an HTTP or model-tool route.
A production trusted state reader/collector is deliberately not configured.
"""

from datetime import UTC, datetime, timedelta
from functools import wraps

from sqlalchemy import select

from app.agent_runtime.authorization import RuntimeActorContext
from app.agent_runtime.repository import RuntimeExecutionFence
from app.core.errors import DomainError
from app.db.models import (
    AgentRuntimeAttemptRow,
    AuditEventRow,
    DevelopmentWorkspaceRow,
    SystemStateRow,
)
from app.development_validation.evidence import assess_receipts, build_execution_plan
from app.development_validation.planner import digest
from app.development_validation.repair import build_repair_evidence
from app.models.agent_runtime import AgentRunAttempt, RecordCheckpointCommand
from app.models.guest_observation import GuestCommandRecoveryStatus
from app.models.validation_execution import ExecutionPlan
from app.models.validation_journal import (
    JournalApproval,
    JournalEntry,
    JournalIntent,
    JournalOwner,
)
from app.models.validation_verdict import ValidationVerdict
from app.operating_source_validation import SOURCE_DECISION, OperatingSourceValidation
from app.operating_sponsor import native_control
from app.validation_journal.reducer import ZERO_DIGEST, fold


def fail(code, message, status=409):
    raise DomainError(code, message, status)


def _pin_queued_source(operation):
    """Keep native measurement outside SQLite writers, including checkpoint replay."""

    @wraps(operation)
    def run(self, actor, workspace_id, request, *args, **kwargs):
        def write():
            return operation(self, actor, workspace_id, request, *args, **kwargs)

        return self.with_queued_source(actor, workspace_id, request, write)

    return run


class ValidationJournalService:
    def __init__(self, app, *, state_reader, receipt_verifier, manual_purpose="publication"):
        if manual_purpose not in {"publication", "committed_head", "review"}:
            raise ValueError("Unsupported validation purpose")
        self.manual_purpose = manual_purpose
        self.app = app
        self.workspace = app.state.self_build_workspace_service
        self.repository = self.workspace.repository
        self.runtime = app.state.agent_runtime_service
        # Trusted host adapters, never values selected by model or request payload.
        self.state_reader = state_reader
        self.verifier = receipt_verifier

    def with_queued_source(self, actor, workspace_id, request, operation):
        """Hold queued source pins through a synchronous operation and its commits.

        Capture before entering any writer. Only physical measurements can be
        reused. The journal must still fence the live authority in each writer.
        """
        hold = getattr(self.state_reader, "with_pins", None)
        if callable(hold):
            with self.repository.sessions() as session:
                event = session.get(AuditEventRow, request.approval_id)
                supervised = getattr(self.app.state, "supervised_validation", None)
                if supervised is not None:
                    scope, check = supervised
                    check()
                    row, _ = self._context(actor, workspace_id, session, write=True)
                    if (
                        scope.workspace_id != row.id
                        or scope.source_actor_id != actor.actor_id
                        or scope.execution_plan_hash != request.expected_plan_hash
                        or scope.validation_approval_id != request.approval_id
                        or scope.purpose != self.manual_purpose
                    ):
                        fail("VALIDATION_OWNER_MISMATCH", "Exact supervised request required.")
                    return hold(row, session, scope.queue_id, operation)
                if event is not None and event.event_type == SOURCE_DECISION:
                    row, _ = self._context(actor, workspace_id, session, write=True)
                    self.repository.leases._require_lease(
                        session,
                        row.task_id,
                        request.worker_id,
                        request.lease_token,
                        datetime.now(UTC),
                    )
                    try:
                        plan = ExecutionPlan.model_validate(event.payload["payload"]["plan"])
                    except (KeyError, TypeError, ValueError):
                        fail("VALIDATION_PLAN_CHANGED", "The source approval is invalid.")
                    binding, _ = OperatingSourceValidation.history(session, event, row, plan)
                    if (
                        actor.actor_id != row.actor_id
                        or plan.execution_plan_hash != request.expected_plan_hash
                    ):
                        fail(
                            "VALIDATION_OWNER_MISMATCH",
                            "Validation requires the original owner and plan.",
                        )
                    return hold(row, session, binding.queue_id, operation)
        return operation()

    def _context(self, actor, workspace_id, session, *, write):
        row = session.get(DevelopmentWorkspaceRow, workspace_id)
        if row is None:
            fail("VALIDATION_WORKSPACE_NOT_FOUND", "Workspace was not found.", 404)
        self.workspace.authorize(actor, row.task_id, session, write=write)
        if row.state != "reserved":
            fail("VALIDATION_OWNER_INACTIVE", "Workspace ownership requires recovery.")
        policy = self.workspace.policies.get(row.repository_id)
        reason = self.repository.reason(session, row, digest(policy.model_dump()))
        if reason is not None:
            fail("VALIDATION_OWNER_INACTIVE", "Workspace ownership requires recovery.")
        self.repository.contract(row)
        run = self.repository.runtime(session, row.runtime_run_id)
        if run.state != "running" or not run.active_attempt_id:
            fail("VALIDATION_ATTEMPT_REQUIRED", "A running owned attempt is required.")
        if self.repository.executor(session, run) != row.worker_id:
            fail("VALIDATION_EXECUTOR_MISMATCH", "Workspace executor differs from runtime.")
        attempt_row = session.get(AgentRuntimeAttemptRow, (run.active_attempt_id, run.run_id))
        try:
            attempt = AgentRunAttempt.model_validate_json(attempt_row.contract_json)
            active = (
                attempt.state.value == "running"
                and attempt.run_id == run.run_id
                and attempt.attempt_id == run.active_attempt_id
                and attempt.attempt_number == run.attempt_count
                and attempt.executor_reference == row.worker_id
            )
        except (AttributeError, ValueError):
            active = False
        if not active:
            fail(
                "VALIDATION_ATTEMPT_REQUIRED",
                "The active native attempt is not running or coherent.",
            )
        return row, run

    def _plan(
        self,
        actor,
        workspace_id,
        session,
        *,
        boundary="publication",
        queue_id=None,
        dispatch_id=None,
        committed_head=False,
        finalize=None,
    ):
        row, run = self._context(actor, workspace_id, session, write=False)

        def checked(state, queued_plan_hash=None, guard=None):
            if (
                state.repository_identity != row.repository_identity
                or state.base_sha != row.plan_json["base_sha"]
            ):
                fail(
                    "VALIDATION_SOURCE_MISMATCH", "Trusted source identity differs from workspace."
                )
            if self.manual_purpose == "review":
                from app.development_agent.source_validation_approval import review_plan

                if queue_id is not None or committed_head or finalize is not None:
                    fail("VALIDATION_PLAN_CHANGED", "Review evidence cannot authorize publication.")
                plan = review_plan(state)
            else:
                plan = build_execution_plan(state, boundary=boundary)
            if queue_id is not None and plan.execution_plan_hash != queued_plan_hash:
                fail(
                    "VALIDATION_PLAN_CHANGED", "Acknowledged validation queue differs from source."
                )
            if finalize is not None:
                return finalize(plan, guard)
            return row, run, plan

        if finalize is not None and (not committed_head or queue_id is None):
            fail("VALIDATION_QUEUE_REQUIRED", "Pinned settlement requires a committed queue.", 403)
        if queue_id is None:
            return checked(self.state_reader(row, session))
        read_for_queue = getattr(self.state_reader, "read_for_queue", None)
        if not callable(read_for_queue):
            fail("VALIDATION_QUEUE_REQUIRED", "Trusted validation queue is unavailable.", 403)
        if finalize is not None:
            return read_for_queue(
                row,
                session,
                queue_id,
                dispatch_id=dispatch_id,
                committed_head=True,
                finalize=checked,
            )
        state, queued_plan_hash = read_for_queue(
            row, session, queue_id, dispatch_id=dispatch_id, committed_head=committed_head
        )
        return checked(state, queued_plan_hash)

    def preview(self, actor, workspace_id):
        with self.repository.sessions() as session:
            return self._plan(actor, workspace_id, session)[2]

    def _operator(self, actor, workspace_id, session):
        operator_id = native_control(self.app, session, workspace_id, actor)
        if operator_id is None:
            fail("VALIDATION_OPERATOR_UNAVAILABLE", "Authenticated operator access is required.")
        row, run = self._context(actor, workspace_id, session, write=True)
        if actor.actor_id in {row.actor_id, run.agent_id}:
            fail("VALIDATION_SELF_APPROVAL_DENIED", "Executor cannot approve validation.", 403)
        if operator_id != actor.actor_id:
            fail("VALIDATION_OPERATOR_REQUIRED", "Use the configured operator identity.", 403)

    def _emit(self, session, actor, task_id, kind, payload):
        self.repository.leases._add_event(
            session,
            "development_validation." + kind,
            "Validation journal authority or evidence",
            task_id=task_id,
            actor_identity_id=actor.actor_id,
            payload=payload,
        )
        session.flush()
        state = session.get(SystemStateRow, 1)
        return session.scalar(
            select(AuditEventRow).where(
                AuditEventRow.event_session_id == state.event_session_id,
                AuditEventRow.sequence_number == state.current_sequence_number,
            )
        )

    def approve(
        self,
        operator,
        workspace_id,
        expected_plan_hash,
        *,
        valid_for_seconds=300,
        manual_selection=None,
    ):
        if type(valid_for_seconds) is not int or not 1 <= valid_for_seconds <= 3600:
            fail("VALIDATION_APPROVAL_INVALID", "Approval lifetime is invalid.")
        with self.repository.leases._write() as session:
            self._operator(operator, workspace_id, session)
            row, _, plan = self._plan(operator, workspace_id, session)
            if plan.execution_plan_hash != expected_plan_hash:
                fail("VALIDATION_PLAN_CHANGED", "Approve the exact validation plan.")
            if plan.validation.blocked_paths:
                fail(
                    "VALIDATION_SOURCE_SCOPE_BLOCKED",
                    "Validation source scope violates repository policy.",
                )
            expires = datetime.now(UTC) + timedelta(seconds=valid_for_seconds)
            event = self._emit(
                session,
                operator,
                row.task_id,
                "approved",
                {
                    "workspaceId": workspace_id,
                    "plan": plan.model_dump(mode="json"),
                    "expiresAt": expires.isoformat(),
                    **(
                        {"manualSelection": manual_selection}
                        if manual_selection is not None
                        else {}
                    ),
                },
            )
            result = JournalApproval(
                approval_id=event.id,
                workspace_id=workspace_id,
                plan=plan,
                approved_by=operator.actor_id,
                expires_at=expires,
            )
        self.repository.leases.repository.refresh_event_cursor()
        return result

    def _fence(self, actor, workspace_id, request, session, *, advancing=False):
        row, run = self._context(actor, workspace_id, session, write=True)
        self.repository.leases._require_lease(
            session, row.task_id, request.worker_id, request.lease_token, datetime.now(UTC)
        )
        if (
            request.worker_id != row.worker_id
            or digest(request.lease_token) != row.lease_fingerprint
        ):
            fail("VALIDATION_OWNER_MISMATCH", "Validation requires the original workspace lease.")
        supervised = getattr(self.app.state, "supervised_validation", None)
        if supervised is not None:
            scope, check = supervised
            check()
            if scope.purpose != self.manual_purpose or (
                actor.actor_id,
                workspace_id,
                request.approval_id,
                request.expected_plan_hash,
            ) != (
                scope.source_actor_id,
                scope.workspace_id,
                scope.validation_approval_id,
                scope.execution_plan_hash,
            ):
                fail("VALIDATION_APPROVAL_REQUIRED", "Supervised scope changed.", 403)
        event = session.get(AuditEventRow, request.approval_id)
        if event is not None and event.event_type == SOURCE_DECISION:
            approval = OperatingSourceValidation(self)
            plan, grant = approval.require_live(session, actor, request, event, row)
            if advancing:
                approval.require_progress(
                    session,
                    actor,
                    row,
                    request,
                    grant,
                    datetime.fromisoformat(event.payload["payload"]["expiresAt"]),
                )
            return row, run, plan
        try:
            payload = event.payload["payload"]
            expires = datetime.fromisoformat(payload["expiresAt"])
            valid = (
                event.event_type == "development_validation.approved"
                and event.task_id == row.task_id
                and payload["workspaceId"] == workspace_id
                and event.actor != actor.actor_id
                and expires.tzinfo is not None
                and expires > datetime.now(UTC)
            )
        except (AttributeError, KeyError, TypeError, ValueError):
            valid = False
        if not valid:
            fail(
                "VALIDATION_APPROVAL_REQUIRED",
                "A current exact operator approval is required.",
                403,
            )
        self._operator(
            RuntimeActorContext(actor_id=event.actor, stable_key="persisted-operator"),
            workspace_id,
            session,
        )
        _, _, plan = self._plan(actor, workspace_id, session)
        if (
            payload.get("plan") != plan.model_dump(mode="json")
            or request.expected_plan_hash != plan.execution_plan_hash
        ):
            fail("VALIDATION_PLAN_CHANGED", "Approved source state or validation policy changed.")
        return row, run, plan

    def _entries(self, session, task_id, journal_id):
        rows = list(
            session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.task_id == task_id,
                    AuditEventRow.event_type == "development_validation.journal_entry",
                    AuditEventRow.payload["payload"]["journalId"].as_string() == journal_id,
                )
                .order_by(AuditEventRow.payload["payload"]["entry"]["sequence"].as_integer())
                .limit(129)
            )
        )
        try:
            return tuple(JournalEntry.model_validate(r.payload["payload"]["entry"]) for r in rows)
        except (KeyError, TypeError, ValueError):
            fail("VALIDATION_JOURNAL_INVALID", "Persisted validation history is malformed.")

    def _append(
        self,
        session,
        actor,
        task_id,
        entries,
        journal_id,
        kind,
        *,
        authorization_approval_id,
        **fields,
    ):
        prior = fold(entries) if entries else None
        payload = dict(
            journal_id=journal_id,
            sequence=1 if prior is None else prior.sequence + 1,
            previous_digest=ZERO_DIGEST if prior is None else prior.digest,
            kind=kind,
            timestamp=datetime.now(UTC),
            **fields,
        )
        provisional = JournalEntry(**payload, entry_digest=ZERO_DIGEST)
        entry = JournalEntry.model_validate(
            {
                **provisional.model_dump(mode="json"),
                "entry_digest": digest(
                    provisional.model_dump(mode="json", exclude={"entry_digest"})
                ),
            }
        )
        snapshot = fold((*entries, entry))
        self._emit(
            session,
            actor,
            task_id,
            "journal_entry",
            {
                "journalId": journal_id,
                "entry": entry.model_dump(mode="json"),
                "authorizationApprovalId": authorization_approval_id,
            },
        )
        return snapshot

    @_pin_queued_source
    def prepare(self, actor, workspace_id, request):
        with self.repository.leases._write() as session:
            row, run, plan = self._fence(actor, workspace_id, request, session, advancing=True)
            owner = JournalOwner(
                workspace_id=workspace_id,
                task_id=row.task_id,
                runtime_run_id=run.run_id,
                attempt_id=run.active_attempt_id,
                worker_id=request.worker_id,
                approval_id=request.approval_id,
                lease_fingerprint=row.lease_fingerprint,
            )
            journal_id = (
                "validation-"
                + digest([workspace_id, plan.execution_plan_hash, run.active_attempt_id])[:40]
            )
            entries = self._entries(session, row.task_id, journal_id)
            intent = JournalIntent(journal_id=journal_id, owner=owner, plan=plan)
            if entries:
                snapshot = fold(entries)
                if (
                    snapshot.intent.plan != plan
                    or snapshot.intent.journal_id != journal_id
                    or snapshot.intent.owner.model_dump(exclude={"approval_id"})
                    != owner.model_dump(exclude={"approval_id"})
                ):
                    fail("VALIDATION_JOURNAL_CONFLICT", "Existing intent has different authority.")
            else:
                snapshot = self._append(
                    session,
                    actor,
                    row.task_id,
                    entries,
                    journal_id,
                    "intent",
                    authorization_approval_id=request.approval_id,
                    intent=intent,
                )
        self.repository.leases.repository.refresh_event_cursor()
        return self.acknowledge(actor, workspace_id, request, snapshot)

    def _checkpoint(self, actor, snapshot):
        owner = snapshot.intent.owner
        identifier = "checkpoint-" + snapshot.intent.journal_id + "-" + str(snapshot.sequence)
        matches = [
            c
            for c in self.runtime.checkpoints_authorized(owner.runtime_run_id, actor)
            if c.checkpoint_id == identifier
        ]
        metadata = dict(
            journalId=snapshot.intent.journal_id,
            journalSequence=snapshot.sequence,
            executionPlanHash=snapshot.intent.plan.execution_plan_hash,
        )
        if matches and (
            len(matches) != 1
            or matches[0].run_id != owner.runtime_run_id
            or matches[0].attempt_id != owner.attempt_id
            or matches[0].integrity_digest != "sha256:" + snapshot.digest
            or matches[0].state_reference != "validation-journal:" + snapshot.intent.journal_id
            or matches[0].resume_cursor != str(snapshot.sequence)
            or matches[0].metadata != metadata
        ):
            fail("VALIDATION_CHECKPOINT_INVALID", "Native checkpoint differs from durable intent.")
        return (matches[0] if matches else None), identifier, metadata

    @_pin_queued_source
    def acknowledge(self, actor, workspace_id, request, snapshot):
        with self.repository.leases._write() as session:
            row, run, plan = self._fence(actor, workspace_id, request, session)
            owner = snapshot.intent.owner
            current = fold(self._entries(session, row.task_id, snapshot.intent.journal_id))
            if (
                current != snapshot
                or owner.workspace_id != workspace_id
                or owner.runtime_run_id != run.run_id
                or owner.attempt_id != run.active_attempt_id
                or owner.worker_id != request.worker_id
                or owner.lease_fingerprint != digest(request.lease_token)
                or snapshot.intent.plan != plan
            ):
                fail(
                    "VALIDATION_OWNER_MISMATCH",
                    "Checkpoint requires exact persisted journal owner.",
                )
        existing, identifier, metadata = self._checkpoint(actor, snapshot)
        if existing is None:
            owner = snapshot.intent.owner
            runtime = self.runtime.read_run_authorized(owner.runtime_run_id, actor)

            def guard(session):
                row, run, plan = self._fence(actor, workspace_id, request, session)
                current = fold(self._entries(session, row.task_id, snapshot.intent.journal_id))
                if (
                    current != snapshot
                    or run.active_attempt_id != owner.attempt_id
                    or plan != snapshot.intent.plan
                ):
                    fail("VALIDATION_JOURNAL_CONFLICT", "Journal changed before acknowledgement.")

            self.runtime.handle_authorized(
                RecordCheckpointCommand(
                    run_id=owner.runtime_run_id,
                    command_id="ack-" + identifier,
                    expected_run_version=runtime.version,
                    timestamp=datetime.now(UTC),
                    checkpoint_id=identifier,
                    attempt_id=owner.attempt_id,
                    state_reference="validation-journal:" + snapshot.intent.journal_id,
                    integrity_digest="sha256:" + snapshot.digest,
                    resume_cursor=str(snapshot.sequence),
                    checkpoint_metadata=metadata,
                ),
                actor,
                execution_fence=RuntimeExecutionFence(
                    task_id=owner.task_id,
                    worker_id=request.worker_id,
                    lease_token=request.lease_token,
                ),
                commit_guard=guard,
            )
        if self._checkpoint(actor, snapshot)[0] is None:
            fail("VALIDATION_CHECKPOINT_INVALID", "Native checkpoint acknowledgement is missing.")
        with self.repository.leases._write() as session:
            row, run, plan = self._fence(actor, workspace_id, request, session)
            current = fold(self._entries(session, row.task_id, snapshot.intent.journal_id))
            if (
                current != snapshot
                or run.active_attempt_id != snapshot.intent.owner.attempt_id
                or plan != snapshot.intent.plan
                or workspace_id != snapshot.intent.owner.workspace_id
            ):
                fail("VALIDATION_JOURNAL_CONFLICT", "Journal authority changed before return.")
        return snapshot

    def read(self, actor, workspace_id, journal_id):
        # History remains readable after lease expiry or runtime terminalization.
        with self.repository.sessions() as session:
            row = session.get(DevelopmentWorkspaceRow, workspace_id)
            if row is None:
                fail("VALIDATION_WORKSPACE_NOT_FOUND", "Workspace was not found.", 404)
            self.workspace.authorize_evidence(actor, row.task_id, workspace_id, session)
            entries = self._entries(session, row.task_id, journal_id)
            if not entries:
                fail("VALIDATION_JOURNAL_NOT_FOUND", "Validation journal was not found.", 404)
            snapshot = fold(entries)
            if snapshot.intent.owner.workspace_id != workspace_id:
                fail("VALIDATION_OWNER_MISMATCH", "Journal belongs to another workspace.")
            return snapshot

    def dispatch_guest_command(
        self,
        actor,
        workspace_id,
        request,
        journal_id,
        *,
        channel,
        binding,
        capsule,
        key_id,
        key_provider,
        boundary_check,
        current_boot=None,
    ):
        from app.validation_journal.guest_command import dispatch

        return dispatch(
            self,
            actor,
            workspace_id,
            request,
            journal_id,
            channel=channel,
            binding=binding,
            capsule=capsule,
            key_id=key_id,
            key_provider=key_provider,
            boundary_check=boundary_check,
            current_boot=current_boot,
        )

    def guest_recovery_status(
        self, actor, workspace_id, journal_id, command_run_id, *, command_keys
    ) -> GuestCommandRecoveryStatus:
        from app.validation_journal.guest_recovery import read_recovery_status

        return read_recovery_status(
            self, actor, workspace_id, journal_id, command_run_id, command_keys=command_keys
        )

    def receive_guest_observation(
        self, actor, workspace_id, request, journal_id, *, channel, collector, binding, capsule
    ):
        from app.validation_journal.guest_evidence import prepare
        from app.validation_runner.guest_channel import NativeGuestObservationChannel

        if not isinstance(channel, NativeGuestObservationChannel):
            fail("GUEST_CHANNEL_UNAVAILABLE", "Protected native result channel required.")
        # Current native authority/checkpoint and original command before I/O.
        expected, snapshot = prepare(
            self, actor, workspace_id, request, journal_id, binding=binding
        )
        if snapshot.steps[-1].state == "measured":
            # One-shot publisher may no longer exist after the receipt was saved.
            # prepare verified its signature, exact started lineage and current
            # authority and recovered the native checkpoint. Never read again.
            measurement = snapshot.steps[-1].receipt.measurement
            if (
                measurement.native_observation_digest is None
                or measurement.guest_binding_digest != digest(expected.model_dump(mode="json"))
            ):
                fail("GUEST_OBSERVATION_INVALID", "Recorded result lacks native guest provenance.")
            return snapshot
        observation = channel.receive(expected)
        # The existing consumer repeats current source/lease/stop authorization
        # after I/O, verifies the HMAC and owns receipt/checkpoint recovery.
        return self.consume_guest_observation(
            actor,
            workspace_id,
            request,
            journal_id,
            collector=collector,
            binding=expected,
            capsule=capsule,
            observation=observation,
        )

    def consume_guest_observation(
        self, actor, workspace_id, request, journal_id, *, collector, binding, capsule, observation
    ):
        from app.validation_journal.guest_evidence import consume

        return consume(
            self,
            actor,
            workspace_id,
            request,
            journal_id,
            collector=collector,
            binding=binding,
            capsule=capsule,
            observation=observation,
        )

    def measure_native_integrity(self, actor, workspace_id, request, journal_id, *, collector):
        from app.validation_runner.collector import NativeIntegrityCollector

        if (
            type(collector) is not NativeIntegrityCollector
            or collector.reader is not self.state_reader
        ):
            fail(
                "NATIVE_INTEGRITY_UNAVAILABLE",
                "The current protected native collector is required.",
            )
        snapshot = self.read(actor, workspace_id, journal_id)
        if (
            not snapshot.steps
            or snapshot.steps[-1].state != "started"
            or snapshot.steps[-1].gate != "repository_integrity"
        ):
            fail(
                "NATIVE_INTEGRITY_UNAVAILABLE",
                "An acknowledged started integrity gate is required.",
            )
        self.acknowledge(actor, workspace_id, request, snapshot)
        command = snapshot.steps[-1]
        receipt = collector.capture(
            actor,
            workspace_id,
            plan=snapshot.intent.plan,
            owner=snapshot.intent.owner,
            command_run_id=command.command_run_id,
            started_at=datetime.now(UTC),
        )
        return self.advance(
            actor,
            workspace_id,
            request,
            journal_id,
            expected_sequence=snapshot.sequence,
            kind="step_result",
            gate=command.gate,
            command_run_id=command.command_run_id,
            receipt=receipt,
        )

    def begin_next_gate(
        self,
        actor,
        workspace_id,
        request,
        journal_id,
        *,
        require_settled=None,
        expected_snapshot=None,
    ):
        """Advance the existing ordered plan, never consume a physical effect claim."""
        snapshot = self.read(actor, workspace_id, journal_id)
        if expected_snapshot is not None and snapshot != expected_snapshot:
            fail("VALIDATION_RECOVERY_REQUIRED", "The measured gate changed before advancement.")
        self.acknowledge(actor, workspace_id, request, snapshot)
        if snapshot.state == "finalized":
            return snapshot
        step = snapshot.steps[-1] if snapshot.steps else None
        if step is not None and step.state == "started":
            return snapshot
        if step is None or step.state != "intended":
            if step is not None and (
                step.state != "measured" or step.receipt.measurement.outcome != "passed"
            ):
                fail("VALIDATION_RECOVERY_REQUIRED", "An unsuccessful gate needs review.")
            if step is not None:
                self.verifier.verify(step.receipt)
            if step is not None and step.gate != "repository_integrity":
                # Receipt capture precedes independent stop and ISO detachment.
                if not callable(require_settled) or require_settled(snapshot) is not None:
                    fail("VALIDATION_RECOVERY_REQUIRED", "Physical gate settlement is required.")
            commands = snapshot.intent.plan.commands
            index = len(snapshot.steps)
            if index == len(commands):
                return self.advance(
                    actor,
                    workspace_id,
                    request,
                    journal_id,
                    expected_sequence=snapshot.sequence,
                    kind="finalized",
                )
            gate = commands[index].gate
            command_run_id = "validation-gate-" + digest([journal_id, index, gate])[:40]
            snapshot = self.advance(
                actor,
                workspace_id,
                request,
                journal_id,
                expected_sequence=snapshot.sequence,
                kind="step_intent",
                gate=gate,
                command_run_id=command_run_id,
            )
            step = snapshot.steps[-1]
        return self.advance(
            actor,
            workspace_id,
            request,
            journal_id,
            expected_sequence=snapshot.sequence,
            kind="step_started",
            gate=step.gate,
            command_run_id=step.command_run_id,
        )

    @_pin_queued_source
    def advance(
        self,
        actor,
        workspace_id,
        request,
        journal_id,
        *,
        expected_sequence,
        kind,
        gate=None,
        command_run_id=None,
        receipt=None,
    ):
        if kind not in {
            "step_intent",
            "step_started",
            "step_result",
            "step_uncertain",
            "finalized",
        }:
            fail("VALIDATION_TRANSITION_INVALID", "Unsupported validation transition.")
        if type(expected_sequence) is not int or not 1 <= expected_sequence < 128:
            fail("VALIDATION_TRANSITION_INVALID", "Expected journal sequence is invalid.")
        if receipt is not None:
            self.verifier.verify(receipt)
        fields = dict(gate=gate, command_run_id=command_run_id, receipt=receipt)
        with self.repository.leases._write() as session:
            row, run, plan = self._fence(
                actor,
                workspace_id,
                request,
                session,
                advancing=kind in {"step_intent", "step_started"},
            )
            entries = self._entries(session, row.task_id, journal_id)
            if not entries:
                fail("VALIDATION_JOURNAL_NOT_FOUND", "Validation journal was not found.", 404)
            current = fold(entries)
            owner = current.intent.owner
            if (
                owner.workspace_id != workspace_id
                or owner.task_id != row.task_id
                or owner.attempt_id != run.active_attempt_id
                or owner.runtime_run_id != run.run_id
                or owner.worker_id != request.worker_id
                or owner.lease_fingerprint != digest(request.lease_token)
                or current.intent.plan != plan
            ):
                fail("VALIDATION_OWNER_MISMATCH", "Journal authority differs from current owner.")
            if current.sequence == expected_sequence + 1:
                prior = entries[-1]
                if (prior.kind, prior.gate, prior.command_run_id, prior.receipt) != (
                    kind,
                    gate,
                    command_run_id,
                    receipt,
                ):
                    fail(
                        "VALIDATION_JOURNAL_CONFLICT", "Transition replay changes recorded content."
                    )
                result = current
            else:
                if current.sequence != expected_sequence:
                    fail("VALIDATION_JOURNAL_CONFLICT", "Journal sequence changed.")
                if self._checkpoint(actor, current)[0] is None:
                    fail(
                        "VALIDATION_RECOVERY_REQUIRED",
                        "Acknowledge durable intent before advancing.",
                    )
                result = self._append(
                    session,
                    actor,
                    row.task_id,
                    entries,
                    journal_id,
                    kind,
                    authorization_approval_id=request.approval_id,
                    **fields,
                )
        self.repository.leases.repository.refresh_event_cursor()
        return self.acknowledge(actor, workspace_id, request, result)

    def reconcile(self, actor, workspace_id, request, journal_id):
        """Acknowledge crash gaps; unfinished side effects become uncertain, never passes.

        This method never re-executes a command or attaches an invented result.
        An already recorded signed result is retained exactly on replay.
        """
        snapshot = self.read(actor, workspace_id, journal_id)
        snapshot = self.acknowledge(actor, workspace_id, request, snapshot)
        if snapshot.steps and snapshot.steps[-1].state in {"intended", "started"}:
            step = snapshot.steps[-1]
            return self.advance(
                actor,
                workspace_id,
                request,
                journal_id,
                expected_sequence=snapshot.sequence,
                kind="step_uncertain",
                gate=step.gate,
                command_run_id=step.command_run_id,
            )
        return snapshot

    def _final_snapshot(self, actor, workspace_id, journal_id):
        snapshot = self.read(actor, workspace_id, journal_id)
        if snapshot.state != "finalized":
            fail("VALIDATION_JOURNAL_NOT_FINALIZED", "Final validation dispositions are required.")
        if self._checkpoint(actor, snapshot)[0] is None:
            fail(
                "VALIDATION_RECOVERY_REQUIRED",
                "Final validation history requires native acknowledgement.",
            )
        return snapshot

    def _approved_hash(self, session, row, snapshot):
        # Approval is independently persisted authority, never a receipt echo.
        owner = snapshot.intent.owner
        approval = session.get(AuditEventRow, owner.approval_id)
        if approval is not None and approval.event_type == SOURCE_DECISION:
            if (owner.workspace_id, owner.task_id, owner.runtime_run_id) != (
                row.id,
                row.task_id,
                row.runtime_run_id,
            ):
                fail("VALIDATION_APPROVAL_REQUIRED", "Source decision owner changed.", 403)
            OperatingSourceValidation.history(session, approval, row, snapshot.intent.plan)
            return snapshot.intent.plan.execution_plan_hash
        try:
            approved = approval.payload["payload"]
            if (
                approval.event_type != "development_validation.approved"
                or approval.task_id != row.task_id
                or approved["workspaceId"] != row.id
                or owner.workspace_id != row.id
                or owner.task_id != row.task_id
                or owner.runtime_run_id != row.runtime_run_id
                or approval.actor
                in {row.actor_id, self.repository.runtime(session, row.runtime_run_id).agent_id}
                or approved["plan"] != snapshot.intent.plan.model_dump(mode="json")
            ):
                raise ValueError("historical approval differs")
            return approved["plan"]["execution_plan_hash"]
        except (AttributeError, KeyError, TypeError, ValueError):
            fail(
                "VALIDATION_APPROVAL_REQUIRED",
                "Original exact operator approval is required.",
                403,
            )

    def assess(
        self,
        actor,
        workspace_id,
        journal_id,
        *,
        now,
        max_age_seconds=3600,
        protected_state_reader=None,
    ):
        """Assess final acknowledged history; this grants no execution authority."""
        snapshot = self._final_snapshot(actor, workspace_id, journal_id)
        with self.repository.sessions() as session:
            row = session.get(DevelopmentWorkspaceRow, workspace_id)
            self.workspace.authorize_evidence(actor, row.task_id, workspace_id, session)
            approved_hash = self._approved_hash(session, row, snapshot)
            if protected_state_reader is None:
                current_state = self.state_reader(row, session)
            else:
                current_state = protected_state_reader(row, session)
        receipts = tuple(step.receipt for step in snapshot.steps if step.receipt is not None)
        return assess_receipts(
            current_state,
            snapshot.intent.plan,
            receipts,
            self.verifier,
            now=now,
            expected_execution_plan_hash=approved_hash,
            max_age_seconds=max_age_seconds,
        )

    def _repair_history(self, actor, session, row, snapshot):
        """Complete bounded same-plan history; callers cannot omit failed attempts."""
        plan = snapshot.intent.plan
        events = list(
            session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.task_id == row.task_id,
                    AuditEventRow.event_type == "development_validation.journal_entry",
                    AuditEventRow.payload["payload"]["entry"]["kind"].as_string() == "intent",
                    AuditEventRow.payload["payload"]["entry"]["intent"]["owner"][
                        "workspace_id"
                    ].as_string()
                    == row.id,
                    AuditEventRow.payload["payload"]["entry"]["intent"]["plan"][
                        "execution_plan_hash"
                    ].as_string()
                    == plan.execution_plan_hash,
                )
                .order_by(AuditEventRow.sequence_number)
                .limit(57)
            )
        )
        # 56 journals * 9 gates stays within the 512-receipt assessment bound.
        if len(events) > 56:
            fail("VALIDATION_HISTORY_LIMIT", "Complete repair history exceeds safe bounds.")
        receipts, seen = [], set()
        for event in events:
            identifier = event.payload["payload"]["journalId"]
            if identifier in seen:
                fail("VALIDATION_JOURNAL_INVALID", "Duplicate validation journal intent.")
            seen.add(identifier)
            prior = fold(self._entries(session, row.task_id, identifier))
            if prior.intent.plan != plan:
                fail("VALIDATION_JOURNAL_INVALID", "Recorded repair history changes plan.")
            self._approved_hash(session, row, prior)
            if self._checkpoint(actor, prior)[0] is None:
                fail("VALIDATION_RECOVERY_REQUIRED", "Repair history requires acknowledgement.")
            receipts.extend(s.receipt for s in prior.steps if s.receipt is not None)
        if snapshot.intent.journal_id not in seen:
            fail("VALIDATION_JOURNAL_INVALID", "Current journal is absent from complete history.")
        return tuple(receipts)

    def diagnose(self, actor, workspace_id, journal_id, *, now, max_age_seconds=3600):
        """Read authenticated persisted history, never caller-submitted evidence."""
        snapshot = self._final_snapshot(actor, workspace_id, journal_id)
        with self.repository.sessions() as session:
            row = session.get(DevelopmentWorkspaceRow, workspace_id)
            self.workspace.authorize(actor, row.task_id, session)
            approved_hash = self._approved_hash(session, row, snapshot)
            current_state = self.state_reader(row, session)
            receipts = self._repair_history(actor, session, row, snapshot)
        return build_repair_evidence(
            current_state,
            snapshot.intent.plan,
            receipts,
            self.verifier,
            now=now,
            expected_execution_plan_hash=approved_hash,
            max_age_seconds=max_age_seconds,
            current_attempt=(
                snapshot.intent.owner.runtime_run_id,
                snapshot.intent.owner.attempt_id,
            ),
        )

    @_pin_queued_source
    def record_verdict(self, actor, workspace_id, request, journal_id, *, expected_journal_digest):
        """Atomically persist a current measured assessment and bounded diagnosis.

        All inputs come from native source observation and acknowledged history.
        The journal digest is the idempotency key. A lost response can be recovered
        by read_verdict without re-executing or reclassifying any command.
        """
        snapshot = self._final_snapshot(actor, workspace_id, journal_id)
        if snapshot.digest != expected_journal_digest:
            fail("VALIDATION_JOURNAL_CONFLICT", "Assess the exact acknowledged journal.")
        with self.repository.leases._write() as session:
            row, run, plan = self._fence(actor, workspace_id, request, session)
            owner = snapshot.intent.owner
            if (
                owner.task_id != row.task_id
                or owner.workspace_id != workspace_id
                or owner.runtime_run_id != run.run_id
                or owner.attempt_id != run.active_attempt_id
                or owner.worker_id != request.worker_id
                or owner.lease_fingerprint != digest(request.lease_token)
            ):
                fail("VALIDATION_OWNER_MISMATCH", "Verdict requires the original live owner.")
            if fold(self._entries(session, row.task_id, journal_id)) != snapshot:
                fail("VALIDATION_JOURNAL_CONFLICT", "Journal changed before assessment.")
            if plan != snapshot.intent.plan:
                fail("VALIDATION_PLAN_CHANGED", "Journal differs from approved current source.")
            approved_hash = self._approved_hash(session, row, snapshot)
            current_state = self.state_reader(row, session)
            if digest(current_state.model_dump(mode="json")) != plan.validation.code_state_hash:
                fail("VALIDATION_SOURCE_MISMATCH", "Source changed during assessment.")
            existing = self._verdict_event(session, row.task_id, workspace_id, journal_id)
            if existing is not None:
                return self._decode_verdict(existing, snapshot)
            now = datetime.now(UTC)
            receipts = tuple(s.receipt for s in snapshot.steps if s.receipt is not None)
            assessment = assess_receipts(
                current_state,
                plan,
                receipts,
                self.verifier,
                now=now,
                expected_execution_plan_hash=approved_hash,
            )
            repair = build_repair_evidence(
                current_state,
                plan,
                self._repair_history(actor, session, row, snapshot),
                self.verifier,
                now=now,
                expected_execution_plan_hash=approved_hash,
                current_attempt=(owner.runtime_run_id, owner.attempt_id),
            )
            provisional = ValidationVerdict(
                workspace_id=workspace_id,
                journal_id=journal_id,
                journal_digest=snapshot.digest,
                approval_id=snapshot.intent.owner.approval_id,
                execution_plan_hash=plan.execution_plan_hash,
                current_code_state_hash=plan.validation.code_state_hash,
                observed_at=now,
                assessment=assessment,
                repair=repair,
                verdict_digest=ZERO_DIGEST,
            )
            verdict = provisional.model_copy(
                update={
                    "verdict_digest": digest(
                        provisional.model_dump(mode="json", exclude={"verdict_digest"})
                    )
                }
            )
            self._emit(
                session,
                actor,
                row.task_id,
                "verdict_recorded",
                {
                    "workspaceId": workspace_id,
                    "journalId": journal_id,
                    "authorizationApprovalId": request.approval_id,
                    "verdict": verdict.model_dump(mode="json"),
                },
            )
        self.repository.leases.repository.refresh_event_cursor()
        return verdict

    def _verdict_event(self, session, task_id, workspace_id, journal_id):
        events = list(
            session.scalars(
                select(AuditEventRow)
                .where(
                    AuditEventRow.task_id == task_id,
                    AuditEventRow.event_type == "development_validation.verdict_recorded",
                    AuditEventRow.payload["payload"]["workspaceId"].as_string() == workspace_id,
                    AuditEventRow.payload["payload"]["journalId"].as_string() == journal_id,
                )
                .limit(2)
            )
        )
        if len(events) > 1:
            fail("VALIDATION_VERDICT_INVALID", "Conflicting persisted validation verdicts.")
        return events[0] if events else None

    def _decode_verdict(self, event, snapshot):
        try:
            verdict = ValidationVerdict.model_validate(event.payload["payload"]["verdict"])
            if (
                digest(verdict.model_dump(mode="json", exclude={"verdict_digest"}))
                != verdict.verdict_digest
                or verdict.journal_digest != snapshot.digest
                or verdict.journal_id != snapshot.intent.journal_id
                or verdict.workspace_id != snapshot.intent.owner.workspace_id
                or verdict.approval_id != snapshot.intent.owner.approval_id
                or verdict.execution_plan_hash != snapshot.intent.plan.execution_plan_hash
                or verdict.current_code_state_hash
                != snapshot.intent.plan.validation.code_state_hash
            ):
                raise ValueError("verdict lineage differs")
            return verdict
        except (KeyError, TypeError, ValueError):
            fail("VALIDATION_VERDICT_INVALID", "Persisted verdict integrity differs.")

    def read_verdict(self, actor, workspace_id, journal_id):
        """Historical read only; use assess for current source/policy/freshness."""
        snapshot = self._final_snapshot(actor, workspace_id, journal_id)
        with self.repository.sessions() as session:
            row = session.get(DevelopmentWorkspaceRow, workspace_id)
            self.workspace.authorize(actor, row.task_id, session)
            self._approved_hash(session, row, snapshot)
            event = self._verdict_event(session, row.task_id, workspace_id, journal_id)
            if event is None:
                fail("VALIDATION_VERDICT_NOT_FOUND", "No recorded verdict exists.", 404)
            return self._decode_verdict(event, snapshot)

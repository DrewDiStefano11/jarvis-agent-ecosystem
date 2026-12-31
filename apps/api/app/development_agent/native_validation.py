"""Trusted B-journal composition for an explicitly operator-selected native commit.
No collector, signing key, guest or passing fixture is configured by default.
"""

from contextvars import ContextVar
from datetime import UTC, datetime
from threading import get_ident

from sqlalchemy import select
from sqlalchemy.event import listen

from app.core.errors import DomainError
from app.db.models import AuditEventRow, TaskLeaseRow
from app.development_agent.context import refuse
from app.development_agent.native_queue import (
    native_plan,
    original_state,
    protected_commit_selection,
    resolved_request,
    selected,
)
from app.development_validation.evidence import assess_receipts, build_execution_plan
from app.github_publication.validation_consumer import require_guard
from app.models.workspace_creation import CreateWorkspaceRequest, WorkspaceCreationRecord
from app.self_build.change_verifier import ChangeVerifier
from app.self_build.native_validation_state import NativeValidationStateReader
from app.self_build.policy import digest
from app.validation_journal.service import ValidationJournalService


def workspace_binding(app, row, session, *, controller_guard=None):
    actor = app.state.agent_runtime_service.authenticate_actor(row.actor_id)
    lease = session.get(TaskLeaseRow, row.task_id)
    creation = WorkspaceCreationRecord.model_validate(row.creation_json["record"])
    if lease is None or lease.worker_id != row.worker_id:
        refuse("DEVELOPMENT_NATIVE_OWNER_CHANGED")
    authority = CreateWorkspaceRequest(
        inspection_id=creation.plan.inspection_id,
        expected_plan_hash=creation.plan.plan_hash,
        approval_id=creation.approval_id,
        worker_id=row.worker_id,
        lease_token=lease.lease_token,
    )
    executor = app.state.development_executor
    executor.dispatches.admission(actor, row.id, authority, advancing=False)
    with executor.dispatches.repository.sessions() as local:
        records = local.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.task_id == row.task_id,
                AuditEventRow.event_type == "development.native.queued",
            )
            .limit(65)
        ).all()
    if len(records) > 64:
        refuse("DEVELOPMENT_NATIVE_QUEUE_LIMIT")
    dispatches = set()
    for event in records:
        from app.models.development_native import NativeQueueSelection

        value = NativeQueueSelection.model_validate(event.payload["payload"]["selection"])
        if value.kind == "commit" and value.workspace_id == row.id:
            dispatches.add(value.dispatch_id)
    if len(dispatches) != 1:
        refuse("DEVELOPMENT_NATIVE_QUEUE_AMBIGUOUS")
    dispatch_id = next(iter(dispatches))
    if controller_guard is None:
        value = selected(executor, actor, row.id, authority, dispatch_id, "commit")
    else:
        value = protected_commit_selection(
            executor, actor, row.id, authority, dispatch_id, session, controller_guard
        )
    if value is None:
        refuse("DEVELOPMENT_NATIVE_QUEUE_REQUIRED")
    return actor, authority, value, resolved_request(value, authority)


def capture(app, actor, workspace_id, request, *, finalize=None):
    executor = app.state.development_executor
    native = app.state.self_build_native_commit_service
    from app.self_build.commit_journal import NativeCommitJournal

    try:
        current = NativeCommitJournal(native).read(actor, workspace_id, request.command_id)
    except DomainError as error:
        if error.code != "GIT_COMMIT_EXECUTION_NOT_FOUND":
            raise
        current = None
    if (
        current is not None
        and current.state == "checkpointed"
        and current.original_approval_id == request.approval_id
        and current.plan.plan_hash == request.expected_plan_hash
    ):
        plan = current.plan
    else:
        plan = native_plan(executor, actor, workspace_id, request)

    if current is not None:

        def measured(state, history, preview, guard):
            if history.original.plan != plan or state.head_sha not in {
                plan.preparation.plan.proposal.parent_sha,
                plan.preparation.plan.proposal.prospective_commit_sha,
            }:
                refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
            if finalize is None:
                return state
            return finalize(state, plan, history.source_snapshot.current_inventory, guard)

        return NativeValidationStateReader(native, lambda row, session: request.command_id).capture(
            actor, workspace_id, request.command_id, finalize=measured
        )
    with native.repository.sessions() as session:
        row, attempt, policy, creation, nonce = native.preparation.live(
            actor, workspace_id, session, request=request
        )
        native.permission(actor, row, session)
        NativeCommitJournal(native).approval(actor, row, plan, request, session)
    source = native.applied.source(actor, workspace_id, plan.preparation.plan.source_edit_record_id)
    if source != plan.applied_source:
        refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")

    handoff = None

    def authority():
        if handoff is not None:
            # Only a post-commit readback after the explicit review pause
            # consumed the source lease. No further effects or reads of Git.
            from app.db.models import TaskRow

            with native.repository.sessions() as session:
                row = native.repository.lookup(session, workspace_id)
                task = session.get(TaskRow, row.task_id)
                if (
                    handoff.workspace_id != workspace_id
                    or handoff.command_id != request.command_id
                    or row.actor_id != actor.actor_id
                    or task.status != "under_review"
                    or task.result != "validation:" + handoff.journal_id
                    or session.get(TaskLeaseRow, row.task_id) is not None
                ):
                    refuse("DEVELOPMENT_NATIVE_OWNER_CHANGED")
            return
        with native.repository.sessions() as session:
            row, live_attempt, live_policy, live_creation, live_nonce = native.preparation.live(
                actor, workspace_id, session, request=request
            )
            native.permission(actor, row, session)
            NativeCommitJournal(native).approval(actor, row, plan, request, session)
            if (live_attempt, live_policy, live_creation, live_nonce) != (
                attempt,
                policy,
                creation,
                nonce,
            ):
                refuse("DEVELOPMENT_NATIVE_OWNER_CHANGED")
        if (
            native.applied.source(actor, workspace_id, plan.preparation.plan.source_edit_record_id)
            != source
        ):
            refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")

    def measured(observation, guard):
        if digest(observation.model_dump(mode="json")) != plan.snapshot_digest:
            refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
        authority()
        guard()
        state = original_state(plan)
        if finalize is None:
            return state
        nonlocal handoff
        from app.self_build.commit_recovery_read import _ReviewHandoff

        result = finalize(state, plan, observation.current_inventory, guard)
        if type(result) is _ReviewHandoff:
            if getattr(app.state, "supervised_validation", None) is None:
                refuse("DEVELOPMENT_NATIVE_OWNER_CHANGED")
            handoff = result
        return result

    from app.self_build.native_artifacts import mutation_artifacts

    artifacts = mutation_artifacts(
        app,
        actor,
        native.preparation.source_record(
            actor, workspace_id, plan.preparation.plan.source_edit_record_id
        ),
    )
    return ChangeVerifier(
        native.preparation.git.tool(),
        authority,
        shared_read=getattr(app.state, "supervised_validation", None) is not None,
    ).inspect(policy, creation, nonce, finalize=measured, native_artifacts=artifacts.artifacts)


class QueuedCommitStateReader:
    def __init__(self, app, *, controller_guard=None):
        self.app = app
        self.controller_guard = controller_guard
        # Only physical measurements may be reused during this synchronous,
        # still-pinned call. Every journal fence resolves live authority afresh.
        self._measurement = ContextVar("queued_measurement", default=None)

    def with_pins(self, row, session, queue_id, operation):
        binding = self._binding(row, session)
        actor, _, selection, request = binding
        if selection.queue_id != queue_id:
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        held = self._measurement.get()
        if held is not None:
            held(row.id, binding)
            return operation()

        def measured(state, plan, inventory, guard):
            active = True
            owner = get_ident()
            workspace_id = row.id

            def current(workspace, live):
                if (
                    not active
                    or get_ident() != owner
                    or workspace != workspace_id
                    or live != binding
                ):
                    refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
                guard(check_authority=False)
                return state, plan, inventory, guard

            token = self._measurement.set(current)
            try:
                return operation()
            finally:
                active = False
                self._measurement.reset(token)

        return capture(self.app, actor, row.id, request, finalize=measured)

    def _read(self, row, session, binding, *, finalize=None):
        actor, _, _, request = binding
        held = self._measurement.get()
        if held is None:
            return capture(self.app, actor, row.id, request, finalize=finalize)
        measured = held(row.id, binding)

        def check_pins(transaction):
            transaction.flush()
            held(row.id, binding)

        listen(session, "before_commit", check_pins, once=True)
        return measured[0] if finalize is None else finalize(*measured)

    def _binding(self, row, session):
        binding = workspace_binding(self.app, row, session, controller_guard=self.controller_guard)
        held = self._measurement.get()
        if held is not None and getattr(self.app.state, "supervised_validation", None) is not None:
            from app.self_build.commit_journal import NativeCommitJournal

            # Reuse only immutable physical measurements, never the actor,
            # authorization, approval windows, lease, attempt, or stop state.
            actor, _, _, request = binding
            _, plan, _, _ = held(row.id, binding)
            live, *_ = self.service.preparation.live(actor, row.id, session, request=request)
            if live is not row:
                refuse("DEVELOPMENT_NATIVE_OWNER_CHANGED")
            _, _, recheck = NativeCommitJournal(self.service).effect_authority(
                actor, row, plan, request, session
            )
            recheck()
        return binding

    def __call__(self, row, session):
        return self._read(row, session, self._binding(row, session))

    def read_for_queue(
        self, row, session, queue_id, *, dispatch_id=None, committed_head=False, finalize=None
    ):
        from app.self_build.commit_journal import NativeCommitJournal

        binding = self._binding(row, session)
        actor, _, selection, request = binding
        if selection.queue_id != queue_id or (
            dispatch_id is not None and selection.dispatch_id != dispatch_id
        ):
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        if not committed_head:
            if finalize is not None:
                refuse("DEVELOPMENT_NATIVE_COMMIT_PENDING")
            return self._read(row, session, binding), selection.validation_execution_plan_hash

        commit = NativeCommitJournal(self.service).history(actor, row.id, request.command_id)
        if commit.current.state != "checkpointed":
            refuse("DEVELOPMENT_NATIVE_COMMIT_PENDING")
        original = original_state(commit.original.plan)
        if (
            build_execution_plan(original, boundary="publication").execution_plan_hash
            != selection.validation_execution_plan_hash
        ):
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        expected = original.model_copy(
            update={
                "head_sha": commit.original.plan.preparation.plan.proposal.prospective_commit_sha
            }
        )

        def verified(measured, plan, _inventory, guard):
            if measured != expected or plan != commit.original.plan:
                refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
            expected_hash = build_execution_plan(
                expected, boundary="publication"
            ).execution_plan_hash
            if finalize is None:
                return measured, expected_hash
            return finalize(measured, expected_hash, guard)

        return self._read(row, session, binding, finalize=verified)

    @property
    def service(self):
        return self.app.state.self_build_native_commit_service

    def source_command(self, actor, row, session):
        current, _, _, request = self._binding(row, session)
        if current.actor_id != actor.actor_id:
            refuse("DEVELOPMENT_NATIVE_OWNER_CHANGED")
        return request

    def _capture(self, actor, workspace_id, request, measured):
        held = self._measurement.get()
        if held is None or getattr(self.app.state, "supervised_validation", None) is None:
            return capture(self.app, actor, workspace_id, request, finalize=measured)
        with self.service.repository.sessions() as session:
            row = self.service.repository.lookup(session, workspace_id)
            binding = self._binding(row, session)
            if binding[0] != actor or binding[3] != request:
                refuse("DEVELOPMENT_NATIVE_OWNER_CHANGED")
            pinned = held(workspace_id, binding)
        return measured(*pinned)

    def capture_source(self, actor, workspace_id, request, *, finalize):
        def measured(state, plan, inventory, guard):
            return finalize(state, plan.preparation.plan.proposal.lineage, inventory, guard)

        return self._capture(actor, workspace_id, request, measured)

    def capture_integrity(self, actor, workspace_id, request, *, finalize):
        def measured(state, plan, inventory, guard):
            return finalize(
                state,
                plan.preparation.plan.proposal.lineage,
                digest(
                    {
                        "native_plan": plan.model_dump(mode="json"),
                        "source_inventory": [item.model_dump(mode="json") for item in inventory],
                        "code_state": state.model_dump(mode="json"),
                    }
                ),
                guard,
            )

        return self._capture(actor, workspace_id, request, measured)


class JournalNativeCommitConsumer:
    def __init__(self, app, journal, *, verified_boundary_guard=None):
        self.app, self.journal, self.boundary_guard = app, journal, verified_boundary_guard

    def _evidence(self, actor, workspace_id, request):
        if getattr(
            self.app.state, "development_commit_validation_consumer", None
        ) is not self or not callable(self.boundary_guard):
            refuse("GIT_COMMIT_VALIDATION_UNAVAILABLE")
        require_guard(self.boundary_guard, "GIT_COMMIT_VALIDATION_UNAVAILABLE")
        with self.journal.repository.sessions() as session:
            row = self.journal.repository.lookup(session, workspace_id)
            owner, authority, value, bound = workspace_binding(self.app, row, session)
        if owner.actor_id != actor.actor_id or bound != request:
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        snapshot = self.journal._final_snapshot(actor, workspace_id, value.validation_journal_id)
        with self.journal.repository.sessions() as session:
            row = self.journal.repository.lookup(session, workspace_id)
            approved = self.journal._approved_hash(session, row, snapshot)
        if (
            approved != value.validation_execution_plan_hash
            or snapshot.intent.plan.execution_plan_hash != value.validation_execution_plan_hash
            or snapshot.intent.owner.attempt_id != value.attempt_id
        ):
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")

        return snapshot, approved

    def _assess(self, snapshot, approved, state, plan, guard):
        original = original_state(plan)
        # Actual native recovery has already proved parent/exact prospective HEAD.
        if state.model_copy(update={"head_sha": original.head_sha}) != original:
            refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
        if build_execution_plan(original, boundary="publication") != snapshot.intent.plan:
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        result = assess_receipts(
            original,
            snapshot.intent.plan,
            tuple(step.receipt for step in snapshot.steps if step.receipt is not None),
            self.journal.verifier,
            now=datetime.now(UTC),
            expected_execution_plan_hash=approved,
        )
        guard()
        require_guard(self.boundary_guard, "GIT_COMMIT_VALIDATION_UNAVAILABLE")
        if result.ready is not True:
            refuse("GITHUB_VALIDATION_PENDING")

    def _proof(self, actor, workspace_id, request):
        snapshot, approved = self._evidence(actor, workspace_id, request)

        def assess(state, plan, _inventory, guard):
            self._assess(snapshot, approved, state, plan, guard)
            return original_state(plan), plan

        return capture(self.app, actor, workspace_id, request, finalize=assess)

    def require_commit(self, actor, workspace_id, request):
        self._proof(actor, workspace_id, request)

    def execution_gate(self, actor, workspace_id, request):
        """One native.execute invocation; rebuild full proof on every retry.

        The runner retains its own complete per-effect source/metadata fences.
        Recursively reopening that namespace during an owned Windows write would
        collide with those exclusive handles. This closure retains no handles or
        global cache and continues checking exact durable B/native authority and
        receipt freshness at every inner guard.
        """
        state, plan = self._proof(actor, workspace_id, request)
        consumer = self

        class ExecutionGate:
            def require_commit(self, current_actor, current_workspace, current_request):
                if (current_actor, current_workspace, current_request) != (
                    actor,
                    workspace_id,
                    request,
                ):
                    refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
                snapshot, approved = consumer._evidence(actor, workspace_id, request)
                current = native_plan(
                    consumer.app.state.development_executor, actor, workspace_id, request
                )
                if current != plan:
                    refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
                consumer._assess(snapshot, approved, state, current, lambda: None)

        return ExecutionGate()


def configure_commit_validation(app, *, receipt_verifier, verified_boundary_guard=None):
    """Trusted host-only composition; keys/guest authority are never HTTP inputs."""
    journal = ValidationJournalService(
        app, state_reader=QueuedCommitStateReader(app), receipt_verifier=receipt_verifier
    )
    consumer = JournalNativeCommitConsumer(
        app, journal, verified_boundary_guard=verified_boundary_guard
    )
    app.state.development_commit_validation_consumer = consumer
    app.state.native_commit_validation_consumer = consumer
    app.state.development_validation_journal_service = journal
    return journal

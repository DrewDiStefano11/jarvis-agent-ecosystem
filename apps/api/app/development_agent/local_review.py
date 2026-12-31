"""Pause a verified non-publishing development attempt. No result acceptance or Git effects."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.event import listen

from app.agent_runtime.repository import RuntimeExecutionFence
from app.db.models import AuditEventRow, TaskLeaseRow, TaskRow
from app.development_agent import native_queue
from app.development_agent.context import refuse
from app.github_publication.validation_consumer import require_guard
from app.models.agent_runtime import ConfirmPauseCommand, RequestPauseCommand
from app.models.operational_authorization import MachineInstallationTrust
from app.models.validation_journal import JournalRequest
from app.operating_source_validation import OperatingSourceValidation
from app.operational_authorization import DECISION_ISSUER
from app.repositories.task_leases import _utc
from app.self_build.commit_journal import NativeCommitJournal
from app.self_build.commit_recovery_read import _ReviewHandoff
from app.self_build.policy import digest

REASON = "development_local_validation_review_required"
DETAIL = "Protected local validation recorded. Independent review is required."
EVENT = "development.local_validation_review_handoff"
INVALID = "DEVELOPMENT_LOCAL_VALIDATION_REQUIRED"


def _proof(journal, actor, snapshot, queue_id):
    # The final native journal checkpoint already binds the complete receipt history.
    checkpoint, identifier, _ = journal._checkpoint(actor, snapshot)
    if checkpoint is None or snapshot.state != "finalized":
        refuse(INVALID)
    return dict(
        schemaName="development-local-review-1",
        queueId=queue_id,
        checkpointId=identifier,
        journalId=snapshot.intent.journal_id,
        journalDigest=snapshot.digest,
        headSha=snapshot.intent.plan.code_state.head_sha,
    )


def _with_source(service, actor, authority, value, snapshot, session, pause):
    app = service.app
    journal = app.state.development_validation_journal_service
    consumer = getattr(app.state, "development_commit_validation_consumer", None)
    if consumer is None or consumer.journal is not journal:
        refuse(INVALID)
    owner = snapshot.intent.owner
    plan = snapshot.intent.plan
    row = service.dispatches.repository.lookup(session, value.workspace_id)
    trust = app.state.operating_authorization.require_installation()
    if (
        type(trust) is not MachineInstallationTrust
        or trust.standing.draft_publication is not None
        or getattr(app.state, "github_publication_service", None) is not None
        or value.queued_by != DECISION_ISSUER
        or value.kind != "commit"
        or value.actor_id != actor.actor_id
        or value.task_id != owner.task_id
        or value.runtime_run_id != owner.runtime_run_id
        or value.attempt_id != owner.attempt_id
        or value.workspace_id != owner.workspace_id
        or owner.worker_id != authority.worker_id
        or owner.lease_fingerprint != digest(authority.lease_token)
        or snapshot.intent.journal_id == value.validation_journal_id
        or plan.validation.boundary != "publication"
    ):
        refuse(INVALID)
    root = native_queue.checked_queue(service, actor, authority, value)
    commit = NativeCommitJournal(app.state.self_build_native_commit_service).read(
        actor, row.id, value.refs["command_id"]
    )
    if (
        commit.state != "checkpointed"
        or commit.original_approval_id != value.refs["approval_id"]
        or commit.plan.plan_hash != value.refs["expected_plan_hash"]
        or commit.plan.preparation.plan.proposal.prospective_commit_sha != plan.code_state.head_sha
        or native_queue.selected(
            service,
            actor,
            row.id,
            authority,
            value.dispatch_id,
            "publication",
            allow_settled_publication=True,
        )
        is not None
        or journal._final_snapshot(actor, row.id, snapshot.intent.journal_id) != snapshot
    ):
        refuse(INVALID)

    event = session.get(AuditEventRow, owner.approval_id)
    binding, source_deadline = OperatingSourceValidation.history(session, event, row, plan)
    if not binding.committed_head or binding.queue_id != value.queue_id:
        refuse(INVALID)
    require_guard(consumer.boundary_guard, INVALID)
    try:
        assessment = journal.assess(
            actor, row.id, snapshot.intent.journal_id, now=datetime.now(UTC)
        )
    except ValueError:
        refuse(INVALID)
    if assessment.ready is not True:
        refuse(INVALID)
    require_guard(consumer.boundary_guard, INVALID)
    # Re-measure the exact committed queue and check the live grant after receipt verification.
    request = JournalRequest(
        expected_plan_hash=plan.execution_plan_hash,
        approval_id=owner.approval_id,
        worker_id=owner.worker_id,
        lease_token=authority.lease_token,
    )

    def require_time(grant):
        native_queue.require_queued_budget(service, root)
        now = datetime.now(UTC)
        if (
            "github.draft" in grant.record.plan.uses
            or now >= min(source_deadline, grant.record.expires_at)
            or any(
                step.receipt is None
                or not now - timedelta(hours=1) <= step.receipt.measurement.finished_at <= now
                for step in snapshot.steps
            )
        ):
            refuse(INVALID)

    def pinned(grant, guard):
        if not callable(guard):
            refuse(INVALID)
        guard()
        require_time(grant)

        def live(transaction):
            current, run = journal._context(actor, row.id, transaction, write=True)
            if (
                run.active_attempt_id != owner.attempt_id
                or run.run_id != owner.runtime_run_id
                or current.task_id != owner.task_id
                or current.lease_fingerprint != owner.lease_fingerprint
                or native_queue.checked_queue(service, actor, authority, value) != root
                or journal._final_snapshot(actor, row.id, snapshot.intent.journal_id) != snapshot
                or app.state.operating_authorization.require_installation() != trust
                or getattr(app.state, "github_publication_service", None) is not None
                or native_queue.selected(
                    service,
                    actor,
                    row.id,
                    authority,
                    value.dispatch_id,
                    "publication",
                    allow_settled_publication=True,
                )
                is not None
            ):
                refuse(INVALID)
            _, renewed = OperatingSourceValidation(journal)._require_plan(
                transaction,
                actor,
                request,
                transaction.get(AuditEventRow, owner.approval_id),
                current,
                plan,
                plan,
            )
            lease = journal.repository.leases._require_lease(
                transaction,
                owner.task_id,
                authority.worker_id,
                authority.lease_token,
                datetime.now(UTC),
            )
            lease_expiry = _utc(lease.expires_at)

            def veto(session):
                # The runtime projection and audit flush happen after the
                # commit guard. Recheck the retained pins before SQL commit.
                session.flush()
                journal.workspace.authorize(actor, owner.task_id, session, write=True)
                guard(check_authority=False)
                require_time(renewed)
                if datetime.now(UTC) >= lease_expiry:
                    refuse(INVALID)

            guard(check_authority=False)
            require_time(renewed)
            listen(transaction, "before_commit", veto, once=True)

        pause(live)
        return _ReviewHandoff(row.id, value.refs["command_id"], snapshot.intent.journal_id)

    result = OperatingSourceValidation(journal).require_live(
        session, actor, request, event, row, expected_plan=plan, finalize=pinned
    )
    if type(result) is not _ReviewHandoff:
        refuse(INVALID)


def handoff(service, actor, authority, value, snapshot):
    journal = service.app.state.development_validation_journal_service
    metadata = _proof(journal, actor, snapshot, value.queue_id)
    leases = service.dispatches.repository.leases
    runtime = service.dispatches.runtime

    def pause(live):
        def settle(session):
            live(session)
            leases.pause_for_review_in_session(
                session,
                value.task_id,
                authority.worker_id,
                authority.lease_token,
                "validation:" + snapshot.intent.journal_id,
            )
            leases._add_event(
                session,
                EVENT,
                DETAIL,
                task_id=value.task_id,
                worker_id=authority.worker_id,
                actor_identity_id=actor.actor_id,
                payload=metadata,
            )

        run = runtime.read_run_authorized(value.runtime_run_id, actor)
        runtime.handle_authorized(
            RequestPauseCommand(
                command_id="local-review-" + value.queue_id,
                timestamp=datetime.now(UTC),
                run_id=value.runtime_run_id,
                expected_run_version=run.version,
                reason_code=REASON,
                source_metadata=metadata,
                detail=DETAIL,
            ),
            actor,
            require_execution_enabled=True,
            execution_fence=RuntimeExecutionFence(
                task_id=value.task_id,
                worker_id=authority.worker_id,
                lease_token=authority.lease_token,
            ),
            commit_guard=settle,
        )

    # Receipt verification and the native scan run before SQLite takes the
    # writer. Both source and Git pins remain held until the pause is durable.
    with service.dispatches.repository.sessions() as session:
        _with_source(service, actor, authority, value, snapshot, session, pause)
    confirm(
        service,
        actor,
        authority.worker_id,
        value.workspace_id,
        runtime.read_run_authorized(value.runtime_run_id, actor),
    )
    return snapshot


def confirm(service, actor, worker_id, workspace_id, run, *, journal=None):
    """Recover a lost confirmation only. No lease, fresh effect or approval is issued."""
    if (
        run.state != "pause_requested"
        or run.pause_reason is None
        or run.pause_reason.code != REASON
    ):
        refuse(INVALID)
    metadata = run.pause_reason.metadata
    repository = service.dispatches.repository
    if journal is None:
        journal = service.app.state.development_validation_journal_service
    elif journal.app is not service.app:
        refuse(INVALID)

    def recorded(session):
        row = repository.lookup(session, workspace_id)
        task = session.get(TaskRow, row.task_id)
        snapshot = journal._final_snapshot(actor, workspace_id, metadata["journalId"])
        owner = snapshot.intent.owner
        events = session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.event_type == EVENT, AuditEventRow.task_id == row.task_id)
            .limit(2)
        ).all()
        if (
            row.actor_id != actor.actor_id
            or row.worker_id != worker_id
            or owner.worker_id != worker_id
            or owner.lease_fingerprint != row.lease_fingerprint
            or owner.task_id != row.task_id
            or owner.runtime_run_id != run.specification.run_id
            or row.runtime_run_id != owner.runtime_run_id
            or owner.attempt_id != run.active_attempt_id
            or task.status != "under_review"
            or task.result != "validation:" + snapshot.intent.journal_id
            or session.get(TaskLeaseRow, row.task_id) is not None
            or _proof(journal, actor, snapshot, metadata["queueId"]) != metadata
            or len(events) != 1
            or events[0].actor != actor.actor_id
            or events[0].payload["payload"] != metadata
        ):
            refuse(INVALID)

    service.dispatches.runtime.handle_authorized(
        ConfirmPauseCommand(
            command_id="local-confirm-" + metadata["queueId"],
            timestamp=datetime.now(UTC),
            run_id=run.specification.run_id,
            expected_run_version=run.version,
            detail=DETAIL,
        ),
        actor,
        commit_guard=recorded,
    )
    repository.leases.repository.reload()

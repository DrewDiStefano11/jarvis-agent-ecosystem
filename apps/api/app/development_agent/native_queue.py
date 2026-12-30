"""Approved request selectors over existing audit/outbox/checkpoints, not effect state.
Native commit/publication journals alone own effect progress and recovery.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.event import listen
from sqlalchemy.exc import SQLAlchemyError

from app.agent_runtime.authorization import RuntimeActorContext
from app.agent_runtime.repository import RuntimeExecutionFence
from app.core.errors import DomainError
from app.db.models import AgentRuntimeRunRow, AuditEventRow, DevelopmentWorkspaceRow, TaskRow
from app.development_agent.context import refuse
from app.development_agent.dispatch import protected_storage
from app.development_agent.repository import DevelopmentAdmissionRow
from app.development_validation.evidence import build_execution_plan
from app.models.agent_runtime import (
    ConfirmPauseCommand,
    RecordCheckpointCommand,
    RequestPauseCommand,
)
from app.models.development_dispatch import DevelopmentAdmission
from app.models.development_native import CommitValidationPreview, NativeQueueSelection
from app.models.development_validation import CodeState, FileChange
from app.models.git_execution import ExecuteNativeCommit, NativeCommitPlan
from app.models.publication_lifecycle import PublicationPlan, PublicationRequest
from app.operating_draft_publication import DRAFT_DECISION, require_retained_provenance
from app.operating_native_commit import COMMIT_DECISION
from app.operating_sponsor import workspace_sponsor
from app.operational_authorization import DECISION_ISSUER
from app.self_build.commit_journal import NativeCommitJournal
from app.self_build.policy import digest

QUEUED = "development.native.queued"
ATTEMPT = "development.native.attempted"
DEFERRED = "development.native.deferred"


def native_plan(service, actor, workspace_id, request):
    with service.dispatches.repository.sessions() as session:
        event = session.get(AuditEventRow, request.approval_id)
        try:
            plan = NativeCommitPlan.model_validate(event.payload["payload"]["plan"])
        except (AttributeError, KeyError, ValueError, TypeError):
            refuse("DEVELOPMENT_NATIVE_APPROVAL_REQUIRED")
        row, *_ = service.app.state.self_build_native_commit_service.preparation.live(
            actor, workspace_id, session, request=request
        )
        NativeCommitJournal(service.app.state.self_build_native_commit_service).approval(
            actor, row, plan, request, session
        )
    return plan


def original_state(plan):
    proposal = plan.preparation.plan.proposal
    return CodeState(
        repository_identity=proposal.repository_identity,
        head_sha=proposal.parent_sha,
        base_sha=proposal.original_base_sha,
        changes=tuple(
            FileChange(
                path=c.path,
                before_hash=None if c.before is None else c.before.sha256,
                after_hash=None if c.after is None else c.after.sha256,
                before_mode=None if c.before is None else c.before.mode,
                after_mode=None if c.after is None else c.after.mode,
            )
            for c in proposal.files
        ),
    )


def checked_dispatch(service, actor, workspace_id, authority, dispatch_id):
    service.enabled()
    root, record = service.check(actor, workspace_id, authority, dispatch_id, advancing=False)
    if record.editing_binding is None or record.response is None:
        refuse("DEVELOPMENT_NATIVE_SOURCE_REQUIRED")
    return root, record


def check_plan(record, plan):
    binding = record.editing_binding
    proposal = plan.preparation.plan.proposal
    context = record.reservation.context
    if (
        plan.preparation.plan.source_edit_record_id != binding.editing_record_id
        or plan.preparation.plan.source_edit_record_plan_hash != binding.editing_plan_hash
        or proposal.workspace_id != context.workspace_id
        or proposal.lineage.runtime_run_id != context.runtime_run_id
        or proposal.lineage.attempt_id != context.runtime_attempt_id
    ):
        refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")


def preview_commit(service, actor, workspace_id, authority, dispatch_id, request):
    _, record = checked_dispatch(service, actor, workspace_id, authority, dispatch_id)
    if request.worker_id != authority.worker_id or request.lease_token != authority.lease_token:
        refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
    plan = native_plan(service, actor, workspace_id, request)
    check_plan(record, plan)
    native = service.app.state.self_build_native_commit_service
    if native.preview(actor, workspace_id, request) != plan:
        refuse("DEVELOPMENT_NATIVE_PLAN_CHANGED")
    return validation_preview(workspace_id, plan)


def validation_preview(workspace_id, plan):
    """Derive queue identifiers only. Enqueue independently verifies the live plan."""
    execution = build_execution_plan(original_state(plan), boundary="publication")
    journal_id = (
        "validation-"
        + digest(
            [
                workspace_id,
                execution.execution_plan_hash,
                plan.preparation.plan.proposal.lineage.attempt_id,
            ]
        )[:40]
    )
    return CommitValidationPreview(native_plan=plan, validation=execution, journal_id=journal_id)


def history(service, actor, root, dispatch_id, session):
    return history_for_owner(service, actor.actor_id, root, dispatch_id, session)


def history_for_owner(service, owner_id, root, dispatch_id, session):
    rows = session.scalars(
        select(AuditEventRow)
        .where(AuditEventRow.task_id == root.plan.task_id, AuditEventRow.event_type == QUEUED)
        .order_by(AuditEventRow.sequence_number)
        .limit(65)
    ).all()
    if len(rows) > 64:
        refuse("DEVELOPMENT_NATIVE_QUEUE_LIMIT")
    active = {}
    for event in rows:
        try:
            value = NativeQueueSelection.model_validate(event.payload["payload"]["selection"])
        except (ValueError, KeyError, TypeError):
            refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
        if (
            event.actor != value.queued_by
            or event.task_id != value.task_id
            or value.actor_id == value.queued_by
        ):
            refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
        if value.dispatch_id != dispatch_id:
            continue
        if (
            value.root_plan_hash != root.plan.plan_hash
            or value.workspace_id != root.plan.workspace_id
            or value.actor_id != owner_id
            or value.runtime_run_id != root.plan.runtime_run_id
            or value.attempt_id != root.plan.attempt_id
        ):
            refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
        previous = active.get(value.kind)
        if value.supersedes_queue_id != (None if previous is None else previous.queue_id):
            refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
        active[value.kind] = value
    return active


def checkpoint(service, actor, value):
    return service.dispatches.checkpoint(
        actor,
        value.runtime_run_id,
        value.attempt_id,
        value.queue_id[:40],
        "native-queued",
        digest(value.model_dump(mode="json")),
        dict(schemaName="development-native-queue-1", queueId=value.queue_id, kind=value.kind),
    )


def require_queue_authority(
    service,
    actor,
    authority,
    value,
    row,
    session,
    *,
    allow_settled_commit=False,
    allow_settled_publication=False,
):
    if value.queued_by != DECISION_ISSUER:
        service.dispatches.creation.operator(
            RuntimeActorContext(actor_id=value.queued_by, stable_key="queued-operator"),
            row,
            session,
        )
        return
    if value.supersedes_queue_id is not None:
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    request = resolved_request(value, authority)
    event = session.get(AuditEventRow, request.approval_id)
    required_type = COMMIT_DECISION if value.kind == "commit" else DRAFT_DECISION
    if event is None or event.event_type != required_type:
        refuse("DEVELOPMENT_NATIVE_APPROVAL_REQUIRED")
    native = service.app.state.self_build_native_commit_service
    if value.kind == "commit":
        plan = NativeCommitPlan.model_validate(event.payload["payload"]["plan"])
        native.permission(actor, row, session)
        journal = NativeCommitJournal(native)
        if allow_settled_commit:
            intent = journal.intent(session, row.id, request.command_id, actor.actor_id)
            if intent is not None:
                current, _ = journal.project(actor, row, intent[0], session)
                if current.state == "checkpointed":
                    if (
                        current.original_approval_id != event.id
                        or current.plan != plan
                        or request.expected_plan_hash != current.plan.plan_hash
                    ):
                        refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
                    return
        journal.approval(actor, row, plan, request, session)
    else:
        configured = getattr(service.app.state, "github_publication_service", None)
        if configured is None:
            refuse("GITHUB_PUBLICATION_UNCONFIGURED")
        plan = PublicationPlan.model_validate(event.payload["payload"]["plan"])
        if allow_settled_publication:
            from app.github_publication.journal import PublicationJournal

            acknowledged = PublicationJournal(configured).acknowledged_draft(
                session, actor, row, request, plan
            )
            if acknowledged is not None:
                configured.permission(actor, row, session)
                require_retained_provenance(configured, session, event, actor, row, plan, request)
                return
        configured.live(actor, request, plan, session)
    decision = event.payload["payload"]["decision"]
    if value.kind == "commit":
        sponsor = workspace_sponsor(
            service.app,
            session,
            row.id,
            decision["policy_id"],
            decision["approved_by"],
            expires_at=datetime.fromisoformat(decision["expires_at"]),
        )
    else:
        sponsor = native.preparation.runtime.authorizer.authenticate(decision["approved_by"])
    service.dispatches.creation.operator(sponsor, row, session)


def acknowledge(service, actor, authority, value):
    existing, identifier = checkpoint(service, actor, value)
    if existing is None:
        snapshot = service.dispatches.runtime.read_run_authorized(value.runtime_run_id, actor)

        def guard(session):
            row, *_ = service.dispatches.creation.fence(
                actor, value.workspace_id, authority, session
            )
            root, _ = service.dispatches.check_in_session(
                actor, value.workspace_id, authority, value.dispatch_id, session, advancing=False
            )
            require_queue_authority(service, actor, authority, value, row, session)
            if history(service, actor, root, value.dispatch_id, session).get(value.kind) != value:
                refuse("DEVELOPMENT_NATIVE_QUEUE_CHANGED")

        service.dispatches.runtime.handle_authorized(
            RecordCheckpointCommand(
                command_id="ack-" + identifier,
                run_id=value.runtime_run_id,
                expected_run_version=snapshot.version,
                attempt_id=value.attempt_id,
                checkpoint_id=identifier,
                state_reference="development:" + value.queue_id[:40],
                integrity_digest="sha256:" + digest(value.model_dump(mode="json")),
                resume_cursor="native-queued",
                timestamp=datetime.now(UTC),
                checkpoint_metadata=dict(
                    schemaName="development-native-queue-1", queueId=value.queue_id, kind=value.kind
                ),
            ),
            actor,
            execution_fence=RuntimeExecutionFence(
                task_id=value.task_id,
                worker_id=authority.worker_id,
                lease_token=authority.lease_token,
            ),
            commit_guard=guard,
        )
    if checkpoint(service, actor, value)[0] is None:
        refuse("DEVELOPMENT_CHECKPOINT_REQUIRED")
    return value


def enqueue(service, operator, actor, workspace_id, dispatch_id, body, *, kind):
    authority = body.authority
    if operator is None and (
        body.execution_actor_id != actor.actor_id or body.supersedes_queue_id is not None
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    root, record = checked_dispatch(service, actor, workspace_id, authority, dispatch_id)
    if not root.plan.limits.queued_for_worker:
        refuse("DEVELOPMENT_WORKER_NOT_QUEUED")
    if kind == "commit":
        preview = preview_commit(
            service, actor, workspace_id, authority, dispatch_id, body.execution
        )
        if (
            body.validation_journal_id != preview.journal_id
            or body.validation_execution_plan_hash != preview.validation.execution_plan_hash
        ):
            refuse("DEVELOPMENT_NATIVE_VALIDATION_CONFLICT")
        request = body.execution
        journal_id, execution_hash = preview.journal_id, preview.validation.execution_plan_hash
    else:
        configured = getattr(service.app.state, "github_publication_service", None)
        if configured is None:
            refuse("GITHUB_PUBLICATION_UNCONFIGURED")
        plan = body.publication.plan
        request = body.publication.execution
        journal_id, execution_hash = plan.validation_journal_id, plan.validation_execution_plan_hash
        current = (
            NativeCommitJournal(service.app.state.self_build_native_commit_service)
            .history(actor, workspace_id, plan.native_command_id)
            .current
        )
        check_plan(record, current.plan)
        if current.state != "checkpointed" or plan.native_plan_hash != current.plan.plan_hash:
            refuse("DEVELOPMENT_NATIVE_COMMIT_PENDING")
        with service.dispatches.repository.sessions() as session:
            configured.live(actor, request, plan, session)
        if request.worker_id != authority.worker_id or request.lease_token != authority.lease_token:
            refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
    payload = dict(
        kind=kind,
        task_id=root.plan.task_id,
        workspace_id=workspace_id,
        dispatch_id=dispatch_id,
        actor_id=actor.actor_id,
        queued_by=DECISION_ISSUER if operator is None else operator.actor_id,
        runtime_run_id=root.plan.runtime_run_id,
        attempt_id=root.plan.attempt_id,
        root_plan_hash=root.plan.plan_hash,
        editing_record_id=record.editing_binding.editing_record_id,
        editing_plan_hash=record.editing_binding.editing_plan_hash,
        refs=request.model_dump(mode="json", exclude={"lease_token"}),
        validation_journal_id=journal_id,
        validation_execution_plan_hash=execution_hash,
        supersedes_queue_id=body.supersedes_queue_id,
    )
    raw = dict(schema_version="1.0", **payload)
    candidate = NativeQueueSelection(**raw, queue_id=digest(raw))
    with service.dispatches.repository.leases._write() as session:
        row, *_ = service.dispatches.creation.fence(actor, workspace_id, authority, session)
        require_queue_authority(service, actor, authority, candidate, row, session)
        service.dispatches.check_in_session(
            actor, workspace_id, authority, dispatch_id, session, advancing=False
        )
        active = history(service, actor, root, dispatch_id, session)
        prior = active.get(kind)
        if prior == candidate:
            value = prior
        else:
            if candidate.supersedes_queue_id != (None if prior is None else prior.queue_id):
                refuse("DEVELOPMENT_NATIVE_QUEUE_CHANGED")
            _require_not_cancelled(service)
            service.dispatches.remaining_seconds(root)
            evidence = dict(selection=candidate.model_dump(mode="json"))
            if operator is None:
                service.app.state.operating_authorization.emit(
                    session, QUEUED, row.task_id, DECISION_ISSUER, evidence
                )
            else:
                service.dispatches.creation.git.event(session, row, operator, QUEUED, evidence)
            value = candidate
    service.dispatches.repository.leases.repository.refresh_event_cursor()
    return acknowledge(service, actor, authority, value)


def selected(
    service, actor, workspace_id, authority, dispatch_id, kind, *, allow_settled_publication=False
):
    root, record = checked_dispatch(service, actor, workspace_id, authority, dispatch_id)
    with service.dispatches.repository.sessions() as session:
        return _validated_selection(
            service,
            actor,
            workspace_id,
            authority,
            dispatch_id,
            kind,
            session,
            root,
            record,
            allow_settled_publication=allow_settled_publication,
        )


def protected_commit_selection(
    service, actor, workspace_id, authority, dispatch_id, session, authority_check
):
    """Read only an acknowledged commit under the installed controller's exact authority."""
    if getattr(service.app.state, "supervised_validation", None) is not None:
        return _supervised_commit_selection(
            service, actor, workspace_id, authority, dispatch_id, session, authority_check
        )
    from app.models.operational_authorization import MachineInstallationTrust

    state = service.app.state
    auth = state.operating_authorization
    trust = auth.require_installation()
    if (
        type(trust) is not MachineInstallationTrust
        or auth.runtime_installation[1] is not authority_check
        or not state.protected_maintenance_only
        or state.settings.model_execution_mode != "disabled"
        or state.settings.model_verified_cloud_enabled
        or state.settings.autonomous_worker_enabled
        or state.settings.remote_operator_id != trust.standing.sponsor_id
        or state.development_model_router is not None
        or service.router is not None
        or service.settings.enabled
        or service.settings.worker_enabled
        or actor.actor_id != trust.standing.runtime_actor_id
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    # No dispatch, inference or new approval is possible in this process. Rebuild the
    # persisted admission, creation fence, scope, lease and both acknowledgments.
    root, record = service.dispatches.check_in_session(
        actor, workspace_id, authority, dispatch_id, session, advancing=False
    )
    if (
        root.approved_by != DECISION_ISSUER
        or not root.plan.limits.queued_for_worker
        or record.editing_binding is None
        or record.response is None
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    return _validated_selection(
        service,
        actor,
        workspace_id,
        authority,
        dispatch_id,
        "commit",
        session,
        root,
        record,
        standing_commit_only=True,
    )


def _supervised_commit_selection(
    service, actor, workspace_id, authority, dispatch_id, session, guard
):
    from app.self_build.commit_execution import APPROVED
    from app.validation_journal.maintenance_entry import SupervisedValidation

    state = service.app.state
    scope, installed = state.supervised_validation
    owner = state.settings.remote_operator_id
    if (
        type(scope) is not SupervisedValidation
        or installed is not guard
        or not callable(guard)
        or not state.protected_maintenance_only
        or not owner
        or owner in (actor.actor_id, DECISION_ISSUER)
        or state.settings.model_execution_mode != "disabled"
        or state.settings.model_verified_cloud_enabled
        or state.settings.autonomous_worker_enabled
        or state.development_model_router is not None
        or service.router is not None
        or service.settings.enabled
        or service.settings.worker_enabled
        or actor.actor_id != scope.source_actor_id
        or workspace_id != scope.workspace_id
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    guard()
    root, record = service.dispatches.check_in_session(
        actor, workspace_id, authority, dispatch_id, session, advancing=True
    )
    if (
        root.approved_by != owner
        or root.plan.task_id != scope.task_id
        or not root.plan.limits.queued_for_worker
        or record.editing_binding is None
        or record.response is None
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    value = _validated_selection(
        service, actor, workspace_id, authority, dispatch_id, "commit", session, root, record
    )
    if (
        value is None
        or value.kind != "commit"
        or value.queued_by != owner
        or value.queue_id != scope.queue_id
        or value.task_id != scope.task_id
        or (
            scope.purpose == "publication"
            and value.validation_execution_plan_hash != scope.execution_plan_hash
        )
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    _require_not_cancelled(service)
    service.dispatches.remaining_seconds(root)
    for reference, kind in (
        (scope.validation_approval_id, "development_validation.approved"),
        (value.refs.get("approval_id"), APPROVED),
    ):
        approval = session.get(AuditEventRow, reference) if reference else None
        if (
            approval is None
            or approval.event_type != kind
            or approval.actor != owner
            or approval.task_id != scope.task_id
        ):
            refuse("DEVELOPMENT_NATIVE_APPROVAL_REQUIRED")
        if reference == scope.validation_approval_id:
            try:
                payload = approval.payload["payload"]
                if (
                    payload["workspaceId"] != scope.workspace_id
                    or payload["plan"]["execution_plan_hash"] != scope.execution_plan_hash
                    or payload["manualSelection"]
                    != {
                        "queueId": scope.queue_id,
                        "dispatchId": dispatch_id,
                        "purpose": scope.purpose,
                    }
                ):
                    raise ValueError
            except (KeyError, TypeError, ValueError):
                refuse("DEVELOPMENT_NATIVE_APPROVAL_REQUIRED")
    guard()
    return value


def _validated_selection(
    service,
    actor,
    workspace_id,
    authority,
    dispatch_id,
    kind,
    session,
    root,
    record,
    *,
    allow_settled_publication=False,
    standing_commit_only=False,
):
    value = history(service, actor, root, dispatch_id, session).get(kind)
    if value is not None:
        if standing_commit_only and (value.kind != "commit" or value.queued_by != DECISION_ISSUER):
            refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
        row = service.dispatches.repository.lookup(session, workspace_id)
        require_queue_authority(
            service,
            actor,
            authority,
            value,
            row,
            session,
            allow_settled_commit=True,
            allow_settled_publication=allow_settled_publication,
        )
    if value is None:
        return None
    if (
        value.editing_record_id != record.editing_binding.editing_record_id
        or value.editing_plan_hash != record.editing_binding.editing_plan_hash
        or checkpoint(service, actor, value)[0] is None
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    return value


def resolved_request(value, authority):
    if value.refs.get("worker_id") != authority.worker_id:
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    model = ExecuteNativeCommit if value.kind == "commit" else PublicationRequest
    return model.model_validate(dict(value.refs, lease_token=authority.lease_token))


def reserve_attempt(service, actor, authority, value):
    with service.dispatches.repository.leases._write() as session:
        service.enabled()
        root, record = service.dispatches.check_in_session(
            actor, value.workspace_id, authority, value.dispatch_id, session, advancing=True
        )
        require_queued_budget(service, root)
        if (
            record.editing_binding is None
            or record.response is None
            or _validated_selection(
                service,
                actor,
                value.workspace_id,
                authority,
                value.dispatch_id,
                value.kind,
                session,
                root,
                record,
            )
            != value
        ):
            refuse("DEVELOPMENT_NATIVE_QUEUE_CHANGED")
        row, *_ = service.dispatches.creation.fence(actor, value.workspace_id, authority, session)
        entries = session.scalars(
            select(AuditEventRow.id)
            .where(
                AuditEventRow.task_id == value.task_id,
                AuditEventRow.event_type == ATTEMPT,
                AuditEventRow.payload["payload"]["queueId"].as_string() == value.queue_id,
            )
            .limit(4)
        ).all()
        if len(entries) >= 3:
            refuse("DEVELOPMENT_NATIVE_ATTEMPTS_EXHAUSTED")

        # The writer holds the original selection stable, but neither the
        # dispatch deadline nor a cancelled poll can be frozen by that lock.
        def check_progress(transaction):
            transaction.flush()
            require_queued_budget(service, root)

        require_queued_budget(service, root)
        listen(session, "before_commit", check_progress, once=True)
        service.dispatches.creation.git.event(
            session, row, actor, ATTEMPT, dict(queueId=value.queue_id, ordinal=len(entries) + 1)
        )


def defer(service, actor, authority, value, error):
    if value is None:
        return
    with service.dispatches.repository.leases._write() as session:
        row, *_ = service.dispatches.creation.fence(actor, value.workspace_id, authority, session)
        previous = session.scalar(
            select(AuditEventRow.id)
            .where(
                AuditEventRow.task_id == value.task_id,
                AuditEventRow.event_type == DEFERRED,
                AuditEventRow.payload["payload"]["queueId"].as_string() == value.queue_id,
                AuditEventRow.payload["payload"]["code"].as_string() == error.code,
            )
            .limit(1)
        )
        if previous is None:
            service.dispatches.creation.git.event(
                session, row, actor, DEFERRED, dict(queueId=value.queue_id, code=error.code)
            )


def _require_not_cancelled(service):
    from app.operating_cancellation import monitor_cancelled

    stopped = getattr(service, "_native_stop", None)
    if monitor_cancelled() or (
        stopped is not None and stopped.get() is not None and stopped.get().is_set()
    ):
        refuse("DEVELOPMENT_AUTHORITY_LOST")


def effect_window(app, session, actor, row, *, standing=False):
    """A veto only, bound to the original admission in this transaction.

    Independent manual operations may predate any development admission. A
    standing effect must have one. The maintenance controller may validate an
    existing queue without enabling its worker or constructing a router.
    """
    worker = getattr(app.state, "development_executor", None)
    _require_not_cancelled(worker)
    root = None
    if standing or session.get(DevelopmentAdmissionRow, row.task_id) is not None:
        if worker is None:
            refuse("DEVELOPMENT_ADMISSION_REQUIRED")
        root, _ = worker.dispatches.document(session, actor, row)
        if (
            (standing and root.approved_by != DECISION_ISSUER)
            or (root.approved_by == DECISION_ISSUER and not root.plan.limits.queued_for_worker)
            or root.plan.worker_id != row.worker_id
            or root.plan.lease_fingerprint != row.lease_fingerprint
            or root.plan.attempt_id
            != worker.dispatches.repository.runtime(session, row.runtime_run_id).active_attempt_id
        ):
            refuse("DEVELOPMENT_ADMISSION_CONFLICT")

    def check():
        _require_not_cancelled(worker)
        if root is None:
            return None
        return worker.dispatches.effect_deadline(root)

    check()
    return check


def require_queued_budget(service, root):
    _require_not_cancelled(service)
    if not service.settings.worker_enabled or not root.plan.limits.queued_for_worker:
        refuse("DEVELOPMENT_WORKER_DISABLED")
    service.dispatches.remaining_seconds(root)


def queued_guard(service, actor, authority, value, *, allow_settled_publication=False) -> None:
    """Publication requires a synchronous guard that returns nothing on success."""
    checked_queue(
        service, actor, authority, value, allow_settled_publication=allow_settled_publication
    )


def checked_queue(service, actor, authority, value, *, allow_settled_publication=False):
    _require_not_cancelled(service)
    root, _ = checked_dispatch(service, actor, value.workspace_id, authority, value.dispatch_id)
    require_queued_budget(service, root)
    if (
        selected(
            service,
            actor,
            value.workspace_id,
            authority,
            value.dispatch_id,
            value.kind,
            allow_settled_publication=allow_settled_publication,
        )
        != value
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_CHANGED")
    require_queued_budget(service, root)
    return root


def review_proof(value, publication):
    metadata = dict(
        schemaName="development-native-review-1",
        queueId=value.queue_id,
        publicationId=publication.operation_id,
        publicationDigest=publication.digest,
        prNumber=publication.pr_number,
    )
    proof = digest(
        dict(
            selection=value.model_dump(mode="json"), publication=publication.model_dump(mode="json")
        )
    )
    return metadata, proof


def review_handoff(service, actor, authority, value, publication):
    """Await human review of the native draft PR, never accept or merge it."""
    queued_guard(service, actor, authority, value, allow_settled_publication=True)
    runtime = service.dispatches.runtime
    metadata, proof = review_proof(value, publication)
    existing, checkpoint_id = service.dispatches.checkpoint(
        actor,
        value.runtime_run_id,
        value.attempt_id,
        value.queue_id[:40],
        "native-review",
        proof,
        metadata,
    )
    reference = "publication:" + publication.operation_id

    def current_receipt(session):
        row, *_ = service.dispatches.creation.fence(actor, value.workspace_id, authority, session)
        root, _ = service.dispatches.check_in_session(
            actor, value.workspace_id, authority, value.dispatch_id, session, advancing=False
        )
        if history(service, actor, root, value.dispatch_id, session).get("publication") != value:
            refuse("DEVELOPMENT_NATIVE_QUEUE_CHANGED")
        require_queue_authority(
            service, actor, authority, value, row, session, allow_settled_publication=True
        )
        if not service.settings.worker_enabled or not root.plan.limits.queued_for_worker:
            refuse("DEVELOPMENT_WORKER_DISABLED")
        service.dispatches.remaining_seconds(root)
        from app.github_publication.journal import PublicationJournal
        from app.github_publication.lifecycle import fold

        configured = service.app.state.github_publication_service
        current = fold(
            PublicationJournal(configured).entries(session, row, publication.operation_id)
        )
        if (
            current != publication
            or current.pr_number is None
            or PublicationJournal(configured).checkpoint(actor, current)[0] is None
        ):
            refuse("DEVELOPMENT_NATIVE_PUBLICATION_CHANGED")

    if existing is None:
        snapshot = runtime.read_run_authorized(value.runtime_run_id, actor)
        runtime.handle_authorized(
            RecordCheckpointCommand(
                command_id="ack-" + checkpoint_id,
                run_id=value.runtime_run_id,
                expected_run_version=snapshot.version,
                attempt_id=value.attempt_id,
                checkpoint_id=checkpoint_id,
                timestamp=datetime.now(UTC),
                state_reference="development:" + value.queue_id[:40],
                integrity_digest="sha256:" + proof,
                resume_cursor="native-review",
                checkpoint_metadata=metadata,
            ),
            actor,
            execution_fence=RuntimeExecutionFence(
                task_id=value.task_id,
                worker_id=authority.worker_id,
                lease_token=authority.lease_token,
            ),
            commit_guard=current_receipt,
        )
    if (
        service.dispatches.checkpoint(
            actor,
            value.runtime_run_id,
            value.attempt_id,
            value.queue_id[:40],
            "native-review",
            proof,
            metadata,
        )[0]
        is None
    ):
        refuse("DEVELOPMENT_CHECKPOINT_REQUIRED")

    def pause_task(session):
        current_receipt(session)
        leases = service.dispatches.repository.leases
        leases.pause_for_review_in_session(
            session, value.task_id, authority.worker_id, authority.lease_token, reference
        )
        leases._add_event(
            session,
            "development.draft_review_handoff",
            "Validated native draft delivered for independent review",
            task_id=value.task_id,
            worker_id=authority.worker_id,
            actor_identity_id=actor.actor_id,
            payload={
                "runId": value.runtime_run_id,
                "attemptId": value.attempt_id,
                "checkpointId": checkpoint_id,
                "reviewProof": proof,
                "publicationId": publication.operation_id,
                "publicationDigest": publication.digest,
                "prNumber": publication.pr_number,
            },
        )

    snapshot = runtime.read_run_authorized(value.runtime_run_id, actor)
    runtime.handle_authorized(
        RequestPauseCommand(
            command_id="review-" + value.queue_id,
            timestamp=datetime.now(UTC),
            run_id=value.runtime_run_id,
            expected_run_version=snapshot.version,
            reason_code="development_pull_request_review_required",
            source_metadata=metadata,
            detail="Native draft pull request awaits independent human review.",
        ),
        actor,
        require_execution_enabled=True,
        execution_fence=RuntimeExecutionFence(
            task_id=value.task_id, worker_id=authority.worker_id, lease_token=authority.lease_token
        ),
        commit_guard=pause_task,
    )
    snapshot = runtime.read_run_authorized(value.runtime_run_id, actor)
    runtime.handle_authorized(
        ConfirmPauseCommand(
            command_id="review-confirm-" + value.queue_id,
            timestamp=datetime.now(UTC),
            run_id=value.runtime_run_id,
            expected_run_version=snapshot.version,
            detail="Native draft pull request awaits independent human review.",
        ),
        actor,
    )
    service.dispatches.repository.leases.repository.reload()
    return publication


def review_record(service, actor, row, snapshot, session):
    from types import SimpleNamespace

    from app.github_publication.journal import PublicationJournal
    from app.github_publication.lifecycle import fold

    run_id, workspace_id = snapshot.specification.run_id, row.id
    metadata = snapshot.pause_reason.metadata
    stored = session.get(DevelopmentAdmissionRow, row.task_id)
    root = DevelopmentAdmission.model_validate(stored.payload)
    if digest(stored.payload) != stored.integrity_digest:
        refuse("DEVELOPMENT_RECORD_INVALID")
    queue = next(
        (
            value
            for value in history(
                service,
                actor,
                root,
                digest([root.plan.task_id, "queued-" + root.plan.plan_hash]),
                session,
            ).values()
            if value.kind == "publication" and value.queue_id == metadata.get("queueId")
        ),
        None,
    )
    if queue is None or (queue.runtime_run_id, queue.task_id, queue.workspace_id) != (
        run_id,
        row.task_id,
        workspace_id,
    ):
        refuse("DEVELOPMENT_NATIVE_QUEUE_INVALID")
    journal = PublicationJournal(
        SimpleNamespace(native=service.app.state.self_build_native_commit_service)
    )
    publication = fold(journal.entries(session, row, metadata.get("publicationId")))
    expected, proof = review_proof(queue, publication)
    task = session.get(TaskRow, row.task_id)
    if (
        metadata != expected
        or publication.pr_number is None
        or task.result != "publication:" + publication.operation_id
        or snapshot.active_attempt_id != queue.attempt_id
        or journal.checkpoint(actor, publication)[0] is None
        or service.dispatches.checkpoint(
            actor,
            run_id,
            queue.attempt_id,
            queue.queue_id[:40],
            "native-review",
            proof,
            expected,
        )[0]
        is None
    ):
        refuse("DEVELOPMENT_NATIVE_REVIEW_INVALID")
    return queue, publication, journal


def confirm_review_handoffs(service, worker_id, actor) -> bool:
    """Only confirm an already durable review pause; never mint effect authority."""
    from app.development_agent import local_review
    from app.github_publication.lifecycle import fold

    runtime = service.dispatches.runtime
    repository = service.dispatches.repository
    with repository.sessions() as session:
        rows = session.execute(
            select(DevelopmentWorkspaceRow.id, DevelopmentWorkspaceRow.runtime_run_id)
            .join(TaskRow, TaskRow.id == DevelopmentWorkspaceRow.task_id)
            .join(
                AgentRuntimeRunRow,
                AgentRuntimeRunRow.run_id == DevelopmentWorkspaceRow.runtime_run_id,
            )
            .where(
                DevelopmentWorkspaceRow.actor_id == actor.actor_id,
                DevelopmentWorkspaceRow.worker_id == worker_id,
                TaskRow.status == "under_review",
                AgentRuntimeRunRow.state == "pause_requested",
            )
            .order_by(DevelopmentWorkspaceRow.id)
            .limit(9)
        ).all()
    if len(rows) > 8:
        refuse("DEVELOPMENT_WORKER_SCAN_LIMIT")
    confirmed = False
    for workspace_id, run_id in rows:
        try:
            snapshot = runtime.read_run_authorized(run_id, actor)
            if snapshot.pause_reason and snapshot.pause_reason.code == local_review.REASON:
                local_review.confirm(service, actor, worker_id, workspace_id, snapshot)
                confirmed = True
                continue
            if (
                snapshot.pause_reason is None
                or snapshot.pause_reason.code != "development_pull_request_review_required"
            ):
                continue
            with repository.sessions() as session:
                row = repository.lookup(session, workspace_id)
                queue, publication, journal = review_record(service, actor, row, snapshot, session)

            def guard(
                session,
                queue=queue,
                workspace_id=workspace_id,
                publication=publication,
                journal=journal,
            ):
                task = session.get(TaskRow, queue.task_id)
                row = repository.lookup(session, workspace_id)
                if (
                    task.status != "under_review"
                    or task.result != "publication:" + publication.operation_id
                    or row.actor_id != actor.actor_id
                    or row.worker_id != worker_id
                    or fold(journal.entries(session, row, publication.operation_id)) != publication
                ):
                    refuse("DEVELOPMENT_NATIVE_REVIEW_INVALID")

            runtime.handle_authorized(
                ConfirmPauseCommand(
                    command_id="review-confirm-" + queue.queue_id,
                    timestamp=datetime.now(UTC),
                    run_id=run_id,
                    expected_run_version=snapshot.version,
                    detail="Native draft pull request awaits independent human review.",
                ),
                actor,
                commit_guard=guard,
            )
            confirmed = True
        except (DomainError, SQLAlchemyError, ValueError, KeyError, TypeError, AttributeError):
            # Corrupt/missing handoff evidence never makes a task effect-eligible.
            continue
    return confirmed


def review_paused(service, actor, workspace_id, authority):
    try:
        with service.dispatches.repository.sessions() as session:
            row = service.dispatches.repository.lookup(session, workspace_id)
            task = session.get(TaskRow, row.task_id)
            snapshot = service.dispatches.runtime.read_run_authorized(row.runtime_run_id, actor)
            if (
                row.actor_id != actor.actor_id
                or row.worker_id != authority.worker_id
                or task.status != "under_review"
                or snapshot.state not in {"pause_requested", "paused"}
                or snapshot.pause_reason is None
                or snapshot.pause_reason.code != "development_pull_request_review_required"
            ):
                return False
            review_record(service, actor, row, snapshot, session)
            return True
    except (DomainError, SQLAlchemyError, ValueError, KeyError, TypeError, AttributeError):
        return False


@protected_storage
def renew_queued(service, actor, workspace_id, authority, dispatch_id):
    """Renew only the current original lease, bounded by its original root budget."""
    root, _ = checked_dispatch(service, actor, workspace_id, authority, dispatch_id)
    if not service.settings.worker_enabled or not root.plan.limits.queued_for_worker:
        refuse("DEVELOPMENT_WORKER_DISABLED")
    seconds = min(
        service.app.state.settings.autonomous_worker_lease_seconds,
        int(service.dispatches.remaining_seconds(root)),
    )
    if seconds < 1:
        refuse("DEVELOPMENT_BUDGET_EXHAUSTED")
    lease = service.dispatches.repository.leases.assert_current(
        root.plan.task_id, authority.worker_id, authority.lease_token
    )
    expiry = lease.expiresAt
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=UTC)
    if (expiry - datetime.now(UTC)).total_seconds() >= seconds / 2:
        return
    value = selected(service, actor, workspace_id, authority, dispatch_id, "publication")
    if value is None:
        value = selected(service, actor, workspace_id, authority, dispatch_id, "commit")
    if value is None:
        refuse("DEVELOPMENT_NATIVE_QUEUE_REQUIRED")
    queued_guard(service, actor, authority, value)
    request = resolved_request(value, authority)
    native = service.app.state.self_build_native_commit_service
    if value.kind == "commit":
        plan = native_plan(service, actor, workspace_id, request)
    else:
        with service.dispatches.repository.sessions() as session:
            event = session.get(AuditEventRow, request.approval_id)
            plan = PublicationPlan.model_validate(event.payload["payload"]["plan"])
    seconds = min(
        service.app.state.settings.autonomous_worker_lease_seconds,
        int(service.dispatches.remaining_seconds(root)),
    )
    if seconds < 1:
        refuse("DEVELOPMENT_BUDGET_EXHAUSTED")

    def guard(session):
        service.enabled()
        if not service.settings.worker_enabled:
            refuse("DEVELOPMENT_WORKER_DISABLED")
        row, *_ = service.dispatches.creation.fence(actor, workspace_id, authority, session)
        current, _ = service.dispatches.check_in_session(
            actor, workspace_id, authority, dispatch_id, session, advancing=False
        )
        if (
            not current.plan.limits.queued_for_worker
            or service.dispatches.remaining_seconds(current) < seconds
            or history(service, actor, current, dispatch_id, session).get(value.kind) != value
        ):
            refuse("DEVELOPMENT_NATIVE_QUEUE_CHANGED")
        require_queue_authority(service, actor, authority, value, row, session)
        if value.kind == "commit":
            native.preparation.live(actor, workspace_id, session, request=request)
            _, _, recheck = NativeCommitJournal(native).effect_authority(
                actor, row, plan, request, session
            )
            recheck()
        else:
            configured = getattr(service.app.state, "github_publication_service", None)
            if configured is None:
                refuse("GITHUB_PUBLICATION_UNCONFIGURED")
            configured.live(actor, request, plan, session)

    service.dispatches.repository.leases.renew_lease(
        root.plan.task_id, authority.worker_id, authority.lease_token, seconds, commit_guard=guard
    )


def advance_queued(service, actor, workspace_id, authority, dispatch_id):
    value = None
    try:
        commit = selected(service, actor, workspace_id, authority, dispatch_id, "commit")
        if commit is None:
            return None
        value = commit
        native = service.app.state.self_build_native_commit_service
        request = resolved_request(commit, authority)
        try:
            current = NativeCommitJournal(native).read(actor, workspace_id, request.command_id)
        except DomainError as error:
            if error.code != "GIT_COMMIT_EXECUTION_NOT_FOUND":
                raise
            current = None
        if current is None or current.state != "checkpointed":
            consumer = getattr(service.app.state, "native_commit_validation_consumer", None)
            if consumer is None:
                refuse("GIT_COMMIT_VALIDATION_UNAVAILABLE")
            from app.self_build.commit_runner import require_validation

            class QueuedGate:
                def require_commit(self, checked_actor, checked_workspace, checked_request):
                    queued_guard(service, actor, authority, value)
                    require_validation(consumer, checked_actor, checked_workspace, checked_request)
                    queued_guard(service, actor, authority, value)

            factory = getattr(consumer, "execution_gate", None)
            if callable(factory):
                queued_guard(service, actor, authority, value)
                consumer = factory(actor, workspace_id, request)
                queued_guard(service, actor, authority, value)
            gate = QueuedGate()
            require_validation(gate, actor, workspace_id, request)
            reserve_attempt(service, actor, authority, value)
            return native.execute(actor, workspace_id, request, validation_gate=gate)
        value = selected(
            service,
            actor,
            workspace_id,
            authority,
            dispatch_id,
            "publication",
            allow_settled_publication=True,
        )
        if value is None:
            return None
        configured = getattr(service.app.state, "github_publication_service", None)
        if configured is None:
            refuse("GITHUB_PUBLICATION_UNCONFIGURED")
        execution = resolved_request(value, authority)
        with service.dispatches.repository.sessions() as session:
            approval = session.get(AuditEventRow, execution.approval_id)
            plan = PublicationPlan.model_validate(approval.payload["payload"]["plan"])
        if (
            plan.native_command_id != request.command_id
            or plan.native_plan_hash != current.plan.plan_hash
        ):
            refuse("DEVELOPMENT_NATIVE_SOURCE_CONFLICT")
        from app.github_publication.journal import PublicationJournal
        from app.github_publication.orchestrator import advance_publication

        operation_id = "publication-" + digest(
            dict(task=plan.task_id, workspace=plan.workspace_id, command=execution.command_id)
        )
        try:
            prior = PublicationJournal(configured).read(actor, workspace_id, operation_id)
            if (
                prior.pr_number is not None
                and PublicationJournal(configured).checkpoint(actor, prior)[0] is not None
            ):
                return review_handoff(service, actor, authority, value, prior)
            if prior.retry_not_before is not None and datetime.now(UTC) < prior.retry_not_before:
                return None
        except DomainError as error:
            if error.code != "GITHUB_PUBLICATION_NOT_FOUND":
                raise
        queued_guard(service, actor, authority, value)
        result = advance_publication(
            configured,
            actor,
            execution,
            plan,
            additional_guard=lambda: queued_guard(service, actor, authority, value),
            before_effect=lambda: reserve_attempt(service, actor, authority, value),
        )
        if result.pr_number is not None:
            return review_handoff(service, actor, authority, value, result)
        return result
    except (DomainError, SQLAlchemyError, ValueError, KeyError, TypeError, AttributeError) as error:
        if not isinstance(error, DomainError):
            error = DomainError(
                "DEVELOPMENT_NATIVE_RECORD_INVALID",
                "Native queued evidence is unavailable or invalid.",
                409,
            )
        try:
            defer(service, actor, authority, value, error)
        except DomainError:
            pass
        return None

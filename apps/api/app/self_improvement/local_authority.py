"""Internal standing authority for controller-created, local, text-only schedule runs."""

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.event import listen

from app.agent_runtime.authorization import (
    RUNTIME_PERMISSION_KEYS,
    RuntimeAuthorizationContext,
    ScheduledPlanningActor,
)
from app.agent_runtime.errors import RuntimePermissionDeniedError
from app.core.errors import DomainError
from app.db.models import (
    AgentPermissionAssignmentRow,
    AgentRuntimeRunRow,
    ModelExecutionRow,
    SystemStateRow,
    TaskLeaseRow,
    TaskRow,
)
from app.goal_planning.guards import task_input_hash, utc
from app.models.domain import Task
from app.self_improvement.engine import digest
from app.self_improvement.repository import ImprovementRecordRow
from app.self_improvement.schedule import policy_digest

PERMISSION = "schedule.local_planning"
KIND = "local_admission"
MAX_PARKED = 8
KEYS = frozenset(RUNTIME_PERMISSION_KEYS.values())


def internal_actor(actor, settings):
    if settings.improvement_schedule_policy.local_runtime_assignment_id:
        return ScheduledPlanningActor(actor.actor_id, actor.stable_key, settings)
    return actor


def denied(reason="local_planning_not_authorized", key=PERMISSION):
    return RuntimePermissionDeniedError(metadata={"permissionKey": key, "reasonCode": reason})


def grant(session, identity, policy):
    assignment = session.get(AgentPermissionAssignmentRow, policy.local_runtime_assignment_id)
    decision = identity.check_permission_resource_access(
        policy.actor_id,
        PERMISSION,
        "administrative_function",
        policy.planner_profile_sha256,
        session=session,
    )
    if (
        not decision.allowed
        or assignment is None
        or "direct:" + assignment.id not in decision.matched_grants
        or assignment.resource_type != "administrative_function"
        or assignment.resource_id != policy.planner_profile_sha256
        or not assignment.expires_at
        or assignment.revoked_at is not None
        or utc(assignment.expires_at) - utc(assignment.starts_at) > timedelta(days=30)
        or not identity.check_resource_access(
            policy.actor_id,
            "administrative_function",
            "improvement_backlog",
            "select_improvement",
            session=session,
        ).allowed
        or not identity.check_resource_access(
            policy.actor_id,
            "administrative_function",
            "improvement_schedule",
            "analyze_improvement",
            session=session,
        ).allowed
        or utc(assignment.expires_at) <= datetime.now(UTC)
    ):
        raise denied()
    return decision


def record_admission(session, identity, policy, task):
    def require_authority(writer):
        try:
            grant(writer, identity, policy)
        except RuntimePermissionDeniedError as exc:
            raise DomainError(
                "SCHEDULE_LOCAL_GRANT_REQUIRED", "Local planning grant unavailable.", 403
            ) from exc

    def before_commit(writer):
        # Check after policy hashing, selection, task and event writes. Expiry
        # aborts all of them in the same transaction.
        writer.flush()
        require_authority(writer)

    require_authority(session)
    listen(session, "before_commit", before_commit, once=True)
    session.add(
        ImprovementRecordRow(
            id=digest([KIND, task.id]),
            kind=KIND,
            baseline_id=policy_digest(policy),
            created_at=datetime.now(UTC),
            payload={
                "task_id": task.id,
                "input": task_input_hash(task),
                "assignment": policy.local_runtime_assignment_id,
            },
        )
    )


def check_task(session, identity, policy, task_id):
    # Only absence of a grant is filled by the exact schedule decision. Unknown,
    # disabled, denied and failed native permissions all remain fail-closed.
    for key in sorted(KEYS):
        decision = identity.check_permission_resource_access(
            policy.actor_id, key, "task", task_id, session=session
        )
        if not decision.allowed and decision.reason_code != "no_applicable_grant":
            raise denied(decision.reason_code, key)


def _prior_closed(session, policy, receipt):
    previous = session.get(AgentPermissionAssignmentRow, receipt["assignment"])
    return bool(
        previous
        and previous.agent_id == policy.actor_id
        and (
            previous.revoked_at
            or (previous.expires_at and utc(previous.expires_at) <= datetime.now(UTC))
        )
    )


def waiting(session, identity, policy, *, include_expired=False):
    """Reserve scope for held work. Only a fresh admission can enter the queue."""
    from app.self_improvement.scheduled_planning import RUN_PREFIX

    expected = policy_digest(policy)
    rows = session.execute(
        select(
            TaskRow.id,
            TaskRow.status,
            AgentRuntimeRunRow.state,
            AgentRuntimeRunRow.run_id,
            ImprovementRecordRow.baseline_id,
            ImprovementRecordRow.payload,
        )
        .join(
            ImprovementRecordRow, ImprovementRecordRow.payload["task_id"].as_string() == TaskRow.id
        )
        .outerjoin(AgentRuntimeRunRow, AgentRuntimeRunRow.task_id == TaskRow.id)
        .where(
            ImprovementRecordRow.kind == KIND,
            ImprovementRecordRow.baseline_id == expected
            if not include_expired
            else ImprovementRecordRow.kind == KIND,
            TaskRow.status.in_(("queued", "retrying")),
            ~select(AgentRuntimeRunRow.run_id)
            .where(
                AgentRuntimeRunRow.task_id == TaskRow.id,
                AgentRuntimeRunRow.run_id != RUN_PREFIX + TaskRow.id,
            )
            .correlate(TaskRow)
            .exists(),
            ~select(TaskLeaseRow.task_id).where(TaskLeaseRow.task_id == TaskRow.id).exists(),
        )
        .order_by(TaskRow.created_at, TaskRow.id)
        .limit(MAX_PARKED + 2)
    ).all()
    eligible, held = [], 0
    seen = set()
    for task_id, status, state, run_id, baseline, receipt in rows:
        if task_id in seen or (run_id is not None and run_id != RUN_PREFIX + task_id):
            continue
        seen.add(task_id)
        interrupted = status == "retrying" and state in {
            "claimed",
            "starting",
            "running",
            "pause_requested",
            "paused",
        }
        if state is not None:
            run = session.get(AgentRuntimeRunRow, RUN_PREFIX + task_id)
            if not run or run.state != state:
                continue
            if interrupted:
                # Only the original recovery path can reclaim this attempt.
                # Count a denial or closed assignment for capacity only.
                if not include_expired:
                    continue
            elif state not in ("created", "queued") or run.attempt_count:
                continue
        if baseline != expected:
            # Retain old work for explicit disposition. Never rebind to a new grant.
            if _prior_closed(session, policy, receipt):
                held += 1
            continue
        try:
            check_task(session, identity, policy, task_id)
        except RuntimePermissionDeniedError as exc:
            if exc.metadata["reasonCode"] in {"explicit_denial", "resource_denial"}:
                held += 1
            else:
                raise
        else:
            if not interrupted:
                eligible.append(({"queued": 0, "created": 1, None: 2}[state], task_id))
    return held, min(eligible, key=lambda item: item[0])[1] if eligible else None


def _held_legacy_task(session, identity, policy):
    """Hold one exact prior scheduler admission without adopting it or clearing its scope."""
    from sqlalchemy.orm import aliased

    from app.self_improvement.backlog_repository import ENTRY_KIND
    from app.self_improvement.schedule import CAPTURE, RESULT

    task_id = policy.hold_unstarted_task_id
    if not task_id:
        return 0
    capture = aliased(ImprovementRecordRow)
    row = session.scalar(
        select(TaskRow)
        .join(
            ImprovementRecordRow,
            ImprovementRecordRow.payload["task_id"].as_string() == TaskRow.id,
        )
        .join(capture, capture.id == ImprovementRecordRow.baseline_id)
        .where(
            TaskRow.id == task_id,
            TaskRow.status == "queued",
            ImprovementRecordRow.kind == RESULT,
            capture.kind == CAPTURE,
            capture.baseline_id != policy_digest(policy),
            ~select(AgentRuntimeRunRow.run_id)
            .where(AgentRuntimeRunRow.task_id == task_id)
            .exists(),
            ~select(TaskLeaseRow.task_id).where(TaskLeaseRow.task_id == task_id).exists(),
        )
        .limit(1)
    )
    if (
        row is None
        or Task.model_validate(row.payload).createdBy != policy.actor_id
        or session.get(ImprovementRecordRow, digest([KIND, task_id])) is not None
        or not session.scalar(
            select(ImprovementRecordRow.id)
            .where(
                ImprovementRecordRow.kind == ENTRY_KIND,
                ImprovementRecordRow.payload["task_id"].as_string() == task_id,
            )
            .limit(1)
        )
    ):
        return 0
    return int(
        any(
            identity.check_permission_resource_access(
                policy.actor_id, RUNTIME_PERMISSION_KEYS[action], "task", task_id, session=session
            ).reason_code
            in {"no_applicable_grant", "explicit_denial", "resource_denial"}
            for action in ("create", "queue")
        )
    )


def parked(session, identity, policy):
    try:
        grant(session, identity, policy)
        held, _ = waiting(session, identity, policy, include_expired=True)
        # A paused plan or failed request awaiting review uses no worker.
        # Failure releases capacity but never qualifies as a saved result.
        # Bound the combined review and denial queue, retaining every scope.
        from app.self_improvement.scheduled_planning import RUN_PREFIX

        expected = policy_digest(policy)
        reviews = session.execute(
            select(TaskRow.id, ImprovementRecordRow.baseline_id, ImprovementRecordRow.payload)
            .join(
                ImprovementRecordRow,
                ImprovementRecordRow.payload["task_id"].as_string() == TaskRow.id,
            )
            .join(AgentRuntimeRunRow, AgentRuntimeRunRow.run_id == RUN_PREFIX + TaskRow.id)
            .join(ModelExecutionRow, ModelExecutionRow.runtime_run_id == AgentRuntimeRunRow.run_id)
            .where(
                ImprovementRecordRow.kind == KIND,
                TaskRow.status == "under_review",
                AgentRuntimeRunRow.task_id == TaskRow.id,
                AgentRuntimeRunRow.state == "paused",
                ModelExecutionRow.stage == "human_review_required",
                ModelExecutionRow.task_id == TaskRow.id,
                ~select(TaskLeaseRow.task_id).where(TaskLeaseRow.task_id == TaskRow.id).exists(),
            )
            .distinct()
            .limit(MAX_PARKED)
        ).all()
        held += sum(
            baseline == expected or _prior_closed(session, policy, receipt)
            for _, baseline, receipt in reviews
        )
        return min(held + _held_legacy_task(session, identity, policy), MAX_PARKED)
    except RuntimePermissionDeniedError:
        return 0


def preflight(session, identity, settings, task_id):
    policy = settings.improvement_schedule_policy
    if (
        settings.model_execution_mode != "local_only"
        or settings.autonomous_worker_actor_id != policy.actor_id
    ):
        raise denied()
    task = session.get(TaskRow, task_id)
    receipt = session.get(ImprovementRecordRow, digest([KIND, task_id]))
    if (
        not settings.autonomous_worker_enabled
        or not policy.local_runtime_assignment_id
        or session.get(SystemStateRow, 1).emergency_stop
        or task is None
        or receipt is None
        or receipt.kind != KIND
        or receipt.baseline_id != policy_digest(policy)
        or receipt.payload
        != {
            "task_id": task_id,
            "input": task_input_hash(Task.model_validate(task.payload)),
            "assignment": policy.local_runtime_assignment_id,
        }
    ):
        raise denied()
    check_task(session, identity, policy, task_id)
    return grant(session, identity, policy)


def authorize_run(identity, actor, operation, spec, session):
    from app.self_improvement.scheduled_planning import RUN_PREFIX, require_scheduled_planning

    settings = actor.settings
    policy = settings.improvement_schedule_policy
    request = spec.autonomous_execution
    if (
        actor.actor_id != policy.actor_id
        or spec.agent_id != policy.actor_id
        or spec.run_id != RUN_PREFIX + spec.task_id
        or spec.parent_run_id
        or spec.maximum_permitted_attempts != 1
        or request is None
        or request.execution_type.value != "planning_review"
        or request.response_format != "planning_review_json_v1"
        or request.maximum_provider_requests != 1
        or request.maximum_repair_calls
        or request.maximum_execution_seconds > 300
        or request.maximum_output_tokens > 1536
        or request.verification_criteria
        or request.correction_policy
        or request.coordinator_verification
        or request.tool_execution_id
    ):
        raise denied()
    with nullcontext(session) if session is not None else identity.sessions() as db:
        if operation != "create":
            try:
                require_scheduled_planning(db, settings, identity, spec)
            except DomainError as exc:
                raise denied() from exc
        decision = preflight(db, identity, settings, spec.task_id)
    return RuntimeAuthorizationContext(
        actor,
        RUNTIME_PERMISSION_KEYS[operation],
        "task",
        spec.task_id,
        False,
        decision.model_copy(update={"decisive_rule": "scheduled_local_planning"}),
        extra={
            "scheduleAssignment": policy.local_runtime_assignment_id,
            "schedulePolicy": policy_digest(policy),
        },
    )


def _require_single_slot(session, task_id):
    # An interrupted run retains its place in the journal, not a worker slot.
    # Recovery competes for the same one lease as a first acquisition.
    busy = session.scalar(
        select(TaskLeaseRow.task_id)
        .join(
            ImprovementRecordRow,
            ImprovementRecordRow.payload["task_id"].as_string() == TaskLeaseRow.task_id,
        )
        .where(ImprovementRecordRow.kind == KIND, TaskLeaseRow.task_id != task_id)
        .limit(1)
    )
    if busy:
        raise denied()


def guard_execution(
    session,
    sessions,
    settings,
    row,
    actor,
    worker_id,
    lease_token,
    *,
    preparing=False,
    reclaiming=False,
):
    """Validate a standing attempt under the writer, returning its bound request."""
    from hashlib import sha256

    from app.identity.service import IdentityService
    from app.models.agent_runtime import AgentRunSnapshot, AgentRunState
    from app.self_improvement.scheduled_planning import is_scheduled_planning

    if not is_scheduled_planning(row.runtime_run_id):
        return
    if (
        not isinstance(actor, ScheduledPlanningActor)
        and not (settings and settings.improvement_schedule_policy.local_runtime_assignment_id)
        and not session.get(ImprovementRecordRow, digest([KIND, row.task_id]))
    ):
        # An ordinary task-specific schedule has no standing admission.
        return
    if not isinstance(actor, ScheduledPlanningActor) or actor.settings is not settings:
        raise denied()
    run = session.get(AgentRuntimeRunRow, row.runtime_run_id)
    task = session.get(TaskRow, row.task_id)
    states = {AgentRunState.RUNNING}
    if preparing:
        states = {AgentRunState.STARTING}
    if reclaiming:
        states.update({AgentRunState.STARTING, AgentRunState.PAUSE_REQUESTED, AgentRunState.PAUSED})
    if (
        run is None
        or task is None
        or task.status != "in_progress"
        or run.state not in {state.value for state in states}
        or run.task_id != row.task_id
        or run.active_attempt_id != row.runtime_attempt_id
        or row.target_agent_id != actor.actor_id
        or row.worker_id != worker_id
        or row.lease_token_fingerprint != sha256(lease_token.encode()).hexdigest()
    ):
        raise denied()
    snapshot = AgentRunSnapshot.model_validate_json(run.snapshot_json)
    spec = snapshot.specification
    request = spec.autonomous_execution
    if (
        snapshot.state.value != run.state
        or snapshot.active_attempt_id != row.runtime_attempt_id
        or spec.run_id != row.runtime_run_id
        or spec.task_id != row.task_id
        or request is None
        or request.context_assembly_id != row.context_assembly_id
        # The single-profile route binds the file via the schedule receipt
        # and direct grant. An explicit request pin selects a pool instead.
        or request.planner_profile_sha256 is not None
        or not settings.improvement_schedule_policy.planner_profile_sha256
        or settings.improvement_schedule_policy.planner_profile_pool
    ):
        raise denied()
    _require_single_slot(session, row.task_id)
    authorize_run(IdentityService(sessions), actor, "start_attempt", spec, session)
    return request


def guard_dispatch(
    session, sessions, settings, row, actor, metadata, first_call, worker_id, lease_token
):
    """Only the original, live scheduled planning attempt can dispatch once."""
    request = guard_execution(session, sessions, settings, row, actor, worker_id, lease_token)
    if request is not None and (
        not first_call
        or row.request_count != 1
        or metadata
        != {
            "provider": request.provider_preference,
            "model": request.model_name,
            "dispatchKind": "initial",
        }
    ):
        raise denied()


def guard_lease(session, sessions, actor, task_id):
    from app.identity.service import IdentityService
    from app.self_improvement.scheduled_planning import RUN_PREFIX

    if not session.get(ImprovementRecordRow, digest([KIND, task_id])):
        return
    if not isinstance(actor, ScheduledPlanningActor):
        raise denied()
    identity = IdentityService(sessions)
    policy = actor.settings.improvement_schedule_policy
    run = session.get(AgentRuntimeRunRow, RUN_PREFIX + task_id)
    if run is None or actor.actor_id != policy.actor_id:
        raise denied()
    if run.state == "queued" and not run.attempt_count:
        _, first = waiting(session, identity, policy)
        if first != task_id:
            raise denied()
    _require_single_slot(session, task_id)
    preflight(session, identity, actor.settings, task_id)

"""Start one independently reviewed scheduled child using existing native runtime authority."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.agent_runtime.errors import AgentRuntimeError
from app.agent_runtime.repository import RuntimeExecutionFence
from app.core.errors import DomainError
from app.db.models import AgentRuntimeRunRow, ResultReviewRow, TaskAttemptRow, TaskLeaseRow, TaskRow
from app.model_qualification.scheduled_routing import installed_execution_allowed
from app.models.agent_runtime import (
    AgentRunSpecification,
    BeginAttemptCommand,
    ClaimAgentRunCommand,
    CreateAgentRunCommand,
    QueueAgentRunCommand,
    StartAttemptCommand,
)
from app.models.operational_authorization import MachineInstallationTrust
from app.operating_standing import _lineage
from app.operational_authorization import deny
from app.routine_deployment import admission_closed
from app.self_build.policy import digest


def _eligible(worker, actor, worker_id, trust, task_id, session):
    state = worker.app.state
    auth = state.operating_authorization
    auth.system(session)
    scope = trust.standing
    settings = state.settings
    policy = settings.improvement_schedule_policy
    task = session.get(TaskRow, task_id)
    if (
        admission_closed(session)
        or not worker.settings.worker_enabled
        or worker.settings.provider not in {"local", "verified"}
        or (
            worker.settings.provider == "verified"
            and (not settings.verified_cloud_execution_allowed or not scope.remote_coding_bindings)
        )
        or not settings.autonomous_worker_enabled
        or not installed_execution_allowed(settings)
        or not policy.queue_planning
        or policy.repo_sha != scope.base_sha
        or policy.maximum_active_tasks != 1
        or settings.autonomous_worker_actor_id != actor.actor_id
        or actor.actor_id != scope.runtime_actor_id
        or auth.require_installation() != trust
        or task is None
        or task.status not in {"queued", "in_progress"}
        or task.retry_count
        or task.priority in {"urgent", "high"}
        or session.scalar(
            select(TaskLeaseRow.task_id)
            .where(
                TaskLeaseRow.task_id != task_id,
                TaskLeaseRow.expires_at > datetime.now(UTC),
                (TaskLeaseRow.worker_id == worker_id)
                | TaskLeaseRow.task_id.startswith("task-improve-dev-"),
            )
            .limit(1)
        )
    ):
        deny("STANDING_OWNER_REQUIRED")
    runtime = state.agent_runtime_service
    workspace = state.self_build_workspace_service
    policy_record = workspace.policies.get(scope.repository_id)
    if (
        policy_record.base_branch != "main"
        or digest(policy_record.model_dump()) != scope.repository_policy_digest
    ):
        deny("STANDING_BASE_CHANGED")
    sponsor = runtime.authorizer.authenticate(scope.sponsor_id)

    def permissions():
        auth.standing_sponsor(sponsor, session)
        workspace.authorize(sponsor, task_id, session, write=True)
        workspace.authorize(actor, task_id, session, write=True)
        state.result_review_service.authorize(actor.actor_id, task.parent_task_id, session=session)
        for operation in ("create", "queue", "claim", "record_checkpoint"):
            runtime.authorizer.authorize_task(actor, operation, task_id=task_id, session=session)

    permissions()
    _, fingerprint = worker.dispatches.task(session, task_id)
    lineage = _lineage(session, task_id, scope, worker.app)
    # Do not spend an attempt on RBAC that expired during the signed lineage checks.
    permissions()
    return "run-standing-" + digest([fingerprint, lineage, trust.model_dump(mode="json")])[:40]


def _start(worker, actor, worker_id, trust, task_id):
    state = worker.app.state
    runtime, leases = state.agent_runtime_service, state.task_leases
    now = datetime.now(UTC)
    with leases.session_factory() as session:
        run_id = _eligible(worker, actor, worker_id, trust, task_id, session)
        rows = session.scalars(
            select(AgentRuntimeRunRow).where(AgentRuntimeRunRow.task_id == task_id).limit(2)
        ).all()
        if len(rows) > 1 or (rows and rows[0].run_id != run_id):
            return False
        lease = session.get(TaskLeaseRow, task_id)
        token = None if lease is None else lease.lease_token
        if lease is not None and (
            lease.worker_id != worker_id or lease.attempt_number != 1 or not rows
        ):
            return False
        if rows:
            if rows[0].state not in {"created", "queued", "claimed", "starting", "running"}:
                return False
            now = rows[0].created_at.replace(tzinfo=UTC)
    spec = AgentRunSpecification(
        run_id=run_id,
        task_id=task_id,
        agent_id=actor.actor_id,
        requested_operation="Reviewed scheduled development",
        created_at=now,
        deadline=now + timedelta(hours=1),
        idempotency_key=run_id,
        maximum_permitted_attempts=1,
    )

    def guard(session):
        if (
            _eligible(worker, actor, worker_id, trust, task_id, session) != run_id
            or datetime.now(UTC) >= spec.deadline
        ):
            deny("STANDING_OWNER_REQUIRED")
        if session.scalar(
            select(AgentRuntimeRunRow.run_id)
            .where(AgentRuntimeRunRow.task_id == task_id, AgentRuntimeRunRow.run_id != run_id)
            .limit(1)
        ):
            deny("STANDING_RUN_INVALID")
        if token is None:
            if session.get(TaskRow, task_id).status != "queued" or session.scalar(
                select(TaskAttemptRow.id).where(TaskAttemptRow.task_id == task_id).limit(1)
            ):
                deny("STANDING_OWNER_REQUIRED")
        else:
            lease = leases._require_lease(session, task_id, worker_id, token, datetime.now(UTC))
            if lease.attempt_number != 1 or session.get(TaskRow, task_id).status != "in_progress":
                deny("STANDING_OWNER_REQUIRED")

    def commit(command):
        runtime.handle_authorized(
            command,
            actor,
            require_execution_enabled=True,
            commit_guard=guard,
            execution_fence=None
            if token is None
            else RuntimeExecutionFence(task_id, worker_id, token),
        )

    if not rows:
        commit(
            CreateAgentRunCommand(specification=spec, command_id=run_id + "-create", timestamp=now)
        )
    for step, command in (
        ("created", QueueAgentRunCommand),
        ("queued", ClaimAgentRunCommand),
        ("claimed", BeginAttemptCommand),
        ("starting", StartAttemptCommand),
    ):
        current = runtime.read_run_authorized(run_id, actor)
        if current.specification != spec:
            deny("STANDING_RUN_INVALID")
        if current.state.value != step:
            continue
        if step == "queued" and token is None:
            owned = leases.acquire_task(worker_id, task_id=task_id, commit_guard=guard)
            if owned is None:
                return False
            token = owned[1].leaseToken
        if (step == "created") != (token is None):
            deny("STANDING_OWNER_REQUIRED")
        params = {}
        if step in ("queued", "claimed"):
            params["executor_reference"] = worker_id
        if step == "starting":
            params["attempt_id"] = current.active_attempt_id
        commit(
            command(
                run_id=run_id,
                command_id=run_id + "-" + step,
                expected_run_version=current.version,
                timestamp=datetime.now(UTC),
                **params,
            )
        )
    current = runtime.read_run_authorized(run_id, actor)
    if current.state.value != "running" or current.specification != spec or token is None:
        return False
    leases.assert_current(task_id, worker_id, token)
    return run_id


def start_reviewed_child(worker, actor, worker_id, trust):
    """No automatic review, role assignment, lease replacement or retry after a lost attempt."""
    if not isinstance(trust, MachineInstallationTrust):
        return
    with worker.app.state.task_leases.session_factory() as session:
        ids = session.scalars(
            select(TaskRow.id)
            .join(
                ResultReviewRow,
                ResultReviewRow.payload["developmentTaskId"].as_string() == TaskRow.id,
            )
            .where(
                TaskRow.status.in_(("queued", "in_progress")),
                ResultReviewRow.decision == "accept",
                TaskRow.id.startswith("task-improve-dev-"),
            )
            .order_by(TaskRow.created_at, TaskRow.id)
            .limit(8)
        ).all()
    for task_id in ids:
        try:
            run_id = _start(worker, actor, worker_id, trust, task_id)
            if run_id:
                return run_id
        except (DomainError, AgentRuntimeError):
            continue

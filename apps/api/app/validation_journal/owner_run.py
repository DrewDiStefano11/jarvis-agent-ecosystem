"""Start a single explicitly requested, task-scoped native run. No grants or credentials."""

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.models.agent_runtime import (
    AgentRunSpecification,
    BeginAttemptCommand,
    ClaimAgentRunCommand,
    CreateAgentRunCommand,
    QueueAgentRunCommand,
    StartAttemptCommand,
)
from app.validation_journal.guest_boot import refuse


def stop_request(task_id, gate):
    if gate not in ("backend_ruff", "backend_tests"):
        refuse()
    return f"Stop the owned validation VM only for {task_id} and its {gate} gate."


@dataclass(frozen=True)
class Claimed:
    run_id: str
    worker_id: str
    lease_token: str = field(repr=False)

    def proof(self):
        return dict(worker_id=self.worker_id, lease_token=self.lease_token)


def claim(runtime, leases, actor, task, *, maintenance, on_lease_prepared=None):
    seconds = 300 if maintenance else 3600
    role = "maintenance" if maintenance else "source"
    if task.status != "queued":
        refuse()
    # Check the full required runtime scope before creating any work.
    for operation in (
        "create",
        "queue",
        "claim",
        "read",
        "record_checkpoint",
        "request_pause",
        "complete_attempt",
    ):
        runtime.authorizer.authorize_task(actor, operation, task_id=task.id)
    now = datetime.now(UTC)
    token = uuid4().hex
    run_id = f"run-{role}-{token}"
    spec = AgentRunSpecification(
        run_id=run_id,
        task_id=task.id,
        agent_id=actor.actor_id,
        requested_operation=task.request,
        created_at=now,
        deadline=now + timedelta(seconds=seconds),
        idempotency_key=f"owner-{token}",
        maximum_permitted_attempts=1,
        metadata={"operation": role},
    )
    result = runtime.handle_authorized(
        CreateAgentRunCommand(
            specification=spec, command_id=f"create-{token}", expected_run_version=0, timestamp=now
        ),
        actor,
    )
    result = runtime.handle_authorized(
        QueueAgentRunCommand(
            run_id=run_id,
            command_id=f"queue-{token}",
            expected_run_version=result.snapshot.version,
            timestamp=datetime.now(UTC),
        ),
        actor,
    )
    worker = leases.register_worker(f"owner-{role}", f"owner-{role}-{token}", lease_seconds=seconds)

    def retain_proof(lease):
        on_lease_prepared(Claimed(run_id, worker.id, lease.leaseToken))

    selected = leases.acquire_task(
        worker.id,
        task_id=task.id,
        lease_seconds=seconds,
        on_lease_prepared=retain_proof if on_lease_prepared is not None else None,
    )
    if not selected or selected[0].id != task.id:
        refuse()
    claimed = Claimed(run_id, worker.id, selected[1].leaseToken)
    runtime.handle_authorized(
        ClaimAgentRunCommand(
            run_id=run_id,
            command_id=f"claim-{token}",
            expected_run_version=result.snapshot.version,
            timestamp=datetime.now(UTC),
            executor_reference=worker.id,
        ),
        actor,
    )
    return claimed


def start(runtime, actor, claimed):
    run = runtime.read_run_authorized(claimed.run_id, actor)
    result = runtime.handle_authorized(
        BeginAttemptCommand(
            run_id=claimed.run_id,
            command_id="begin-" + claimed.run_id,
            expected_run_version=run.version,
            timestamp=datetime.now(UTC),
            executor_reference=claimed.worker_id,
        ),
        actor,
    )
    runtime.handle_authorized(
        StartAttemptCommand(
            run_id=claimed.run_id,
            command_id="start-" + claimed.run_id,
            expected_run_version=result.snapshot.version,
            timestamp=datetime.now(UTC),
            attempt_id=result.snapshot.active_attempt_id,
        ),
        actor,
    )


def finish_stop(context, profile, record, pin):
    """Record a verified off/detach for the dedicated trial stop actor only.

    The protected settlement record is written before this step, so loss of the
    process between the two runtime commands needs no further VM action.
    """
    from app.agent_runtime.repository import RuntimeExecutionFence
    from app.db.models import AuditEventRow, TaskLeaseRow, TaskRow
    from app.models.agent_runtime import CompleteAgentRunCommand, CompleteAttemptCommand
    from app.models.validation_cleanup import ContainmentPlan
    from app.self_build.policy import digest
    from app.validation_journal.containment import APPROVED
    from app.validation_journal.maintenance_watch import MaintenanceWatchContext

    scope = profile.supervised
    service = context.containment
    runtime = service.runtime
    if not scope.maintenance_actor_id or not scope.maintenance_task_ids:
        refuse()
    approval = record["stopApproval"]
    actor = runtime.authenticate_actor(scope.maintenance_actor_id)
    result = "validation-stop:" + pin

    def proof(session):
        context.authority_check()
        event = session.get(AuditEventRow, approval)
        if not event or event.event_type != APPROVED or event.actor != profile.operator_id:
            refuse()
        plan = ContainmentPlan.model_validate(event.payload["payload"]["plan"])
        owner = plan.owner
        source, original, execution = service._source(session, context.registration_id)
        if (
            event.task_id != owner.task_id
            or owner.actor_id != actor.actor_id
            or owner.task_id not in scope.maintenance_task_ids
            or plan.registration_id != context.registration_id
            or plan.source != source
            or original != plan.source_actor_id
            or original != scope.source_actor_id
            or execution != plan.execution_plan_hash
            or execution != scope.execution_plan_hash
            or source.registration.owner.task_id != scope.task_id
            or source.registration.owner.approval_id != scope.validation_approval_id
            or source.registration.owner.workspace_id != scope.workspace_id
            or source.journal_id != record["journal"]
            or digest(plan.model_dump(mode="json", exclude={"plan_hash"})) != plan.plan_hash
        ):
            refuse()
        history = service._history(plan, approval, session)
        if (
            not history
            or history[-1].kind not in {"observed", "reconciled"}
            or history[-1].observation is None
            or service._checkpoint(actor, plan, history[0])[0] is None
        ):
            refuse()
        return plan

    with service.leases._write() as session:
        plan = proof(session)
        owner = plan.owner
        task = session.get(TaskRow, owner.task_id)
        run = runtime.read_run_authorized(owner.run_id, actor)
        if (
            run.specification.task_id != owner.task_id
            or run.specification.agent_id != actor.actor_id
            or task is None
            or task.original_request != run.specification.requested_operation
            or task.original_request
            != stop_request(
                scope.task_id,
                ("backend_ruff", "backend_tests")[scope.maintenance_task_ids.index(owner.task_id)],
            )
        ):
            refuse()
        if task.status == "completed":
            if (
                task.result != result
                or run.state != "succeeded"
                or session.get(TaskLeaseRow, owner.task_id) is not None
            ):
                refuse()
            return task.id
        token = MaintenanceWatchContext._original_lease(session, owner)

    def live(session):
        if proof(session) != plan or datetime.now(UTC) >= plan.deadline:
            refuse()
        service._operator(runtime.authenticate_actor(profile.operator_id), plan, session)
        service._permission(actor.actor_id, scope.task_id, session)

    def complete(session):
        live(session)
        service.leases.complete_task_in_session(
            session, owner.task_id, owner.worker_id, token, result
        )

    fence = RuntimeExecutionFence(
        task_id=owner.task_id, worker_id=owner.worker_id, lease_token=token
    )

    def send(command, guard):
        return runtime.handle_authorized(
            command,
            actor,
            execution_fence=fence,
            require_execution_enabled=True,
            commit_guard=guard,
        ).snapshot

    if run.active_attempt_id:
        if run.active_attempt_id != owner.attempt_id or run.state != "running":
            refuse()
        run = send(
            CompleteAttemptCommand(
                command_id="attempt-stop-" + pin,
                attempt_id=owner.attempt_id,
                run_id=owner.run_id,
                expected_run_version=run.version,
                timestamp=datetime.now(UTC),
                source_metadata={"settlement": pin},
            ),
            live,
        )
    completed = send(
        CompleteAgentRunCommand(
            command_id="finish-stop-" + pin,
            run_id=owner.run_id,
            expected_run_version=run.version,
            timestamp=datetime.now(UTC),
            source_metadata={"settlement": pin},
        ),
        complete,
    )
    if completed.state != "succeeded":
        refuse()
    service.leases.repository.reload()
    return owner.task_id

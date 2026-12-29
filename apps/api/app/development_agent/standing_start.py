"""Start one independently reviewed scheduled child using existing native runtime authority."""

import asyncio
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.agent_runtime.errors import AgentRuntimeError
from app.agent_runtime.repository import RuntimeExecutionFence
from app.core.errors import DomainError
from app.db.models import (
    AgentRuntimeRunRow,
    ResultReviewRow,
    TaskAttemptRow,
    TaskLeaseRow,
    TaskRow,
)
from app.development_agent.repository import DevelopmentAdmissionRow
from app.model_qualification.roles import QualificationRole
from app.model_qualification.scheduled_routing import (
    installed_execution_allowed,
    load_qualified_coder,
    ranked_installed_profiles,
)
from app.models.agent_runtime import (
    AgentRunSpecification,
    BeginAttemptCommand,
    ClaimAgentRunCommand,
    CreateAgentRunCommand,
    QueueAgentRunCommand,
    StartAttemptCommand,
)
from app.models.development_dispatch import DevelopmentLimits
from app.models.operational_authorization import MachineInstallationTrust
from app.operating_cancellation import guard_commit, require_active, run_native
from app.operating_standing import _lineage, recheck_reviewer
from app.operational_authorization import deny
from app.routine_deployment import admission_closed
from app.self_build.policy import digest


def _signed_remote(worker, scope):
    state = worker.app.state
    config = worker.settings
    routes = getattr(state, "standing_routes", None)
    if (
        not scope.remote_coding_bindings
        or not state.settings.verified_cloud_execution_allowed
        or routes is None
    ):
        return None
    selected = routes.role_binding(config.hosted_provider, "coding")
    if selected is None or selected[2] not in scope.remote_coding_bindings:
        return None
    grant, binding, pin = selected
    if grant.provider != config.hosted_provider or binding.model != config.model:
        return None
    return pin


async def qualified_coder(worker, scope):
    """Resolve the real route before spending the single reviewed attempt."""
    app = worker.app
    config = worker.settings
    options = dict(
        queued_for_worker=True,
        maximum_dispatches=1,
        maximum_reserved_output_tokens=4096,
        completion_criteria=(
            "Implement the independently reviewed task within its selected files.",
        ),
    )
    if config.provider == "verified":
        from app.development_agent.config import hosted_route_digest, refresh_development_router
        from app.model_qualification.scheduled_routing import load_qualified_remote_coder

        binding = _signed_remote(worker, scope)
        if binding is None:
            return None
        router = refresh_development_router(app)
        if router is None:
            return None
        provider = router.registry.get(config.hosted_provider)
        limits = DevelopmentLimits(
            provider=provider.name,
            model=provider.default_model,
            hosted_route_digest=hosted_route_digest(provider),
            coding_qualification_sha256=binding,
            **options,
        )
        load_qualified_remote_coder(app, limits, binding)
        return limits
    if config.provider != "local" or worker.router is None:
        return None
    pool = config.coding_profile_pool
    pins = tuple(pin for pin in scope.coding_profiles if not pool or pin in pool)
    if not pins:
        return None
    ranked = await ranked_installed_profiles(
        app.state.settings, pins, QualificationRole.CODING, worker.router.registry.list()
    )
    for pin, profile in ranked:
        if profile.provider == "ollama" and (pool or profile.model == config.model):
            return DevelopmentLimits(
                provider=profile.provider,
                model=profile.model,
                local_endpoint=worker.router.registry.get(profile.provider).base_url,
                coding_profile_sha256=pin,
                **options,
            )
    return None


def _require_coder(worker, scope, limits):
    # No provider request inside a runtime transaction. Re-read current signed
    # membership and role evidence. Actual dispatch still checks the model again.
    config = worker.settings
    if config.provider == "verified":
        if (
            limits.coding_qualification_sha256 is None
            or limits.coding_qualification_sha256 != _signed_remote(worker, scope)
            or (config.hosted_provider, config.model) != (limits.provider, limits.model)
        ):
            deny("STANDING_OWNER_REQUIRED")
        return
    pool = config.coding_profile_pool
    pin = limits.coding_profile_sha256
    if (
        config.provider != "local"
        or limits.provider != "ollama"
        or pin not in scope.coding_profiles
        or (pool and pin not in pool)
        or (not pool and limits.model != config.model)
        or worker.router is None
        or worker.router.registry.get("ollama").base_url != limits.local_endpoint
    ):
        deny("STANDING_OWNER_REQUIRED")
    load_qualified_coder(worker.app.state.settings, limits)


def _eligible(worker, actor, worker_id, trust, task_id, session, limits):
    require_active()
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

    def permissions(*, after_review=False):
        auth.standing_sponsor(sponsor, session)
        if after_review:
            # The final installation exchange can cross a qualification or
            # timed denial. Check both after it, before spending a lease.
            _require_coder(worker, scope, limits)
            recheck_reviewer(session, task_id, worker.app)
        workspace.authorize(sponsor, task_id, session, write=True)
        workspace.authorize(actor, task_id, session, write=True)
        state.result_review_service.authorize(actor.actor_id, task.parent_task_id, session=session)
        for operation in ("create", "queue", "claim", "record_checkpoint"):
            runtime.authorizer.authorize_task(actor, operation, task_id=task_id, session=session)

    permissions()
    _, fingerprint = worker.dispatches.task(session, task_id)
    lineage = _lineage(session, task_id, scope, worker.app)
    permissions(after_review=True)
    require_active()
    return "run-standing-" + digest([fingerprint, lineage, trust.model_dump(mode="json")])[:40]


def _start(worker, actor, worker_id, trust, task_id, limits):
    state = worker.app.state
    runtime, leases = state.agent_runtime_service, state.task_leases
    now = datetime.now(UTC)
    with leases.session_factory() as session:
        run_id = _eligible(worker, actor, worker_id, trust, task_id, session, limits)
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
            _eligible(worker, actor, worker_id, trust, task_id, session, limits) != run_id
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
        guard_commit(session)

    def commit(command):
        require_active()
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
            require_active()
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


def _reviewed_tasks(worker, trust):
    state = worker.app.state
    with state.task_leases.session_factory() as session:
        state.operating_authorization.system(session)
        if (
            admission_closed(session)
            or not state.settings.autonomous_worker_enabled
            or not installed_execution_allowed(state.settings)
            or state.settings.autonomous_worker_actor_id != trust.standing.runtime_actor_id
            or state.operating_authorization.require_installation() != trust
        ):
            return ()
        return session.scalars(
            select(TaskRow.id)
            .join(
                ResultReviewRow,
                ResultReviewRow.payload["developmentTaskId"].as_string() == TaskRow.id,
            )
            .outerjoin(DevelopmentAdmissionRow, DevelopmentAdmissionRow.task_id == TaskRow.id)
            .where(
                DevelopmentAdmissionRow.task_id.is_(None),
                TaskRow.status.in_(("queued", "in_progress")),
                ResultReviewRow.decision == "accept",
                TaskRow.id.startswith("task-improve-dev-"),
            )
            .order_by(TaskRow.created_at, TaskRow.id)
            .limit(8)
        ).all()


async def start_reviewed_child(worker, actor, worker_id, trust):
    """Only a signed, available coding role may spend the sole child attempt."""
    if (
        not isinstance(trust, MachineInstallationTrust)
        or trust.standing is None
        or trust.standing.runtime_actor_id != actor.actor_id
        or not worker.settings.worker_enabled
    ):
        return None
    try:
        ids = await asyncio.to_thread(_reviewed_tasks, worker, trust)
        if not ids:
            return None
        limits = await qualified_coder(worker, trust.standing)
    except DomainError:
        return None
    if limits is None:
        return None
    for task_id in ids:
        try:
            run_id = await run_native(_start, worker, actor, worker_id, trust, task_id, limits)
            if run_id:
                return run_id
        except (DomainError, AgentRuntimeError):
            continue
    return None

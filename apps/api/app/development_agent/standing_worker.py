"""Advance only reviewed, already leased native work under the pinned standing scope."""

import asyncio
from datetime import UTC, datetime

from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import AgentRuntimeRunRow, AuditEventRow, TaskLeaseRow, TaskRow
from app.development_agent import native_queue
from app.development_agent.context import refuse
from app.development_agent.repository import DevelopmentAdmissionRow
from app.development_agent.source_validation_approval import approve_policy_source_validation
from app.development_agent.standing_start import start_reviewed_child
from app.model_qualification.roles import QualificationRole
from app.model_qualification.scheduled_routing import ranked_installed_profiles
from app.models.development_agent import ContextSelection
from app.models.development_dispatch import DevelopmentLimits
from app.models.development_native import QueueDevelopmentCommit, QueueDevelopmentPublication
from app.models.git_execution import ExecuteNativeCommit, PreviewNativeCommit
from app.models.operational_authorization import (
    ApproveOperatingDraft,
    ApproveOperatingNativeCommit,
    ApproveOperatingSourceValidation,
    MachineInstallationTrust,
    RuntimeGrantIntent,
    StandingIntent,
    UseRuntimeGrant,
)
from app.models.publication_lifecycle import AdvancePublication, PublicationRequest
from app.models.self_build import WorkspaceIntent
from app.models.validation_journal import JournalRequest
from app.operating_development import GrantMonitor, OperatingDevelopment
from app.operating_native_commit import approve
from app.operational_authorization import DECISION_ISSUER
from app.self_build.commit_journal import NativeCommitJournal


async def admit_owned(worker, actor, worker_id):
    """Only independent acceptance can introduce a reviewed child for development."""
    app = worker.app
    if not app.state.settings.operating_verifier_trust_json or worker.settings.provider not in {
        "local",
        "verified",
    }:
        return
    try:
        trust = app.state.operating_authorization.trust()
        scope = trust.standing
        if scope is None or scope.runtime_actor_id != actor.actor_id:
            return
        started = await asyncio.to_thread(start_reviewed_child, worker, actor, worker_id, trust)
        if isinstance(trust, MachineInstallationTrust) and not started:
            return
        with worker.dispatches.repository.sessions() as session:
            app.state.operating_authorization.system(session)
            rows = session.execute(
                select(AgentRuntimeRunRow.run_id, TaskLeaseRow.lease_token)
                .join(TaskLeaseRow, TaskLeaseRow.task_id == AgentRuntimeRunRow.task_id)
                .join(TaskRow, TaskRow.id == AgentRuntimeRunRow.task_id)
                .outerjoin(DevelopmentAdmissionRow, DevelopmentAdmissionRow.task_id == TaskRow.id)
                .where(
                    TaskLeaseRow.worker_id == worker_id,
                    TaskLeaseRow.expires_at > datetime.now(UTC),
                    TaskRow.parent_task_id.is_not(None),
                    TaskRow.status == "in_progress",
                    AgentRuntimeRunRow.agent_id == actor.actor_id,
                    AgentRuntimeRunRow.state == "running",
                    AgentRuntimeRunRow.active_attempt_id.is_not(None),
                    DevelopmentAdmissionRow.task_id.is_(None),
                )
                .limit(2)
            ).all()
        if len(rows) != 1:
            return
        run_id, token = rows[0]
        if started and started != run_id:
            return
        workspace = WorkspaceIntent(
            runtime_run_id=run_id, repository_id=scope.repository_id, base_sha=scope.base_sha
        )
        plan = app.state.self_build_workspace_service.preview(actor, workspace)
        intent = StandingIntent(
            **workspace.model_dump(),
            expected_plan_hash=plan.plan_hash,
            worker_id=worker_id,
            lease_token=token,
        )
        service = OperatingDevelopment(app)
        # The first poll can issue a challenge. Only an independent authenticated
        # readback unlocks the next poll, and only for this original run.
        try:
            reservation, use = await asyncio.to_thread(service.reserve, actor, intent)
        except DomainError as error:
            if error.code == "INSTALLATION_CHECK_PENDING":
                _hold_pending(app, actor, intent, plan)
            raise
        monitor = GrantMonitor(app, actor, use)
        selection = ContextSelection(paths=scope.source_validation.allowed_paths)
        args = actor, reservation.workspace_id, monitor
        if worker.settings.provider == "verified":
            from app.development_agent.config import hosted_route_digest, refresh_development_router
            from app.model_qualification.scheduled_routing import load_qualified_remote_coder

            refresh_development_router(app)
            router = app.state.development_model_router
            if router is None:
                return
            provider = router.registry.get(worker.settings.hosted_provider)
            selected = app.state.standing_routes.role_binding(provider.name, "coding")
            if selected is None:
                return
            _, _, binding = selected
            if binding not in scope.remote_coding_bindings:
                return
            limits = DevelopmentLimits(
                provider=provider.name,
                model=provider.default_model,
                hosted_route_digest=hosted_route_digest(provider),
                coding_qualification_sha256=binding,
                queued_for_worker=True,
                maximum_dispatches=1,
                maximum_reserved_output_tokens=4096,
                completion_criteria=(
                    "Implement the independently reviewed task within its selected files.",
                ),
            )
            load_qualified_remote_coder(app, limits, binding)
            authority = await monitor.run(service.materialize, *args)
            await monitor.run(service.admit, *args, authority, selection, limits)
            return
        pool = worker.settings.coding_profile_pool
        pins = tuple(pin for pin in scope.coding_profiles if not pool or pin in pool)
        ranked = await ranked_installed_profiles(
            app.state.settings, pins, QualificationRole.CODING, worker.router.registry.list()
        )
        for pin, profile in ranked:
            if profile.provider != "ollama" or (
                not pool and profile.model != worker.settings.model
            ):
                continue
            limits = DevelopmentLimits(
                provider=profile.provider,
                model=profile.model,
                local_endpoint=worker.router.registry.get(profile.provider).base_url,
                coding_profile_sha256=pin,
                queued_for_worker=True,
                maximum_dispatches=1,
                maximum_reserved_output_tokens=4096,
                completion_criteria=(
                    "Implement the independently reviewed task within its selected files.",
                ),
            )
            authority = await monitor.run(service.materialize, *args)
            await monitor.run(service.admit, *args, authority, selection, limits)
            return
    except DomainError:
        # An ineligible child or pending controller cannot starve unrelated work.
        return


def _hold_pending(app, actor, intent, plan):
    """A pending readback may maintain its original lease, never the policy deadline."""
    auth = app.state.operating_authorization
    leases = app.state.task_leases
    lease = leases.assert_current(plan.task_id, intent.worker_id, intent.lease_token)
    seconds = app.state.settings.autonomous_worker_lease_seconds
    if (lease.expiresAt.replace(tzinfo=UTC) - datetime.now(UTC)).total_seconds() >= seconds / 2:
        return
    approval = auth.issue_standing(actor, intent)
    until = int((approval.policy.expires_at - datetime.now(UTC)).total_seconds())
    if until < seconds:
        return

    def guard(session):
        workspace = app.state.self_build_workspace_service
        run = workspace.repository.runtime(session, intent.runtime_run_id)
        current, _ = auth.current(session, approval.policy_id, datetime.now(UTC))
        workspace.authorize(actor, plan.task_id, session, write=True)
        workspace._reservation_owner(intent, plan, run, session, datetime.now(UTC))
        if (
            current != approval
            or run.state != "running"
            or workspace._workspace_plan(intent, run) != plan
        ):
            refuse("STANDING_AUTHORITY_CHANGED")

    leases.renew_lease(
        plan.task_id, intent.worker_id, intent.lease_token, seconds, commit_guard=guard
    )


def active_monitor(worker, actor, workspace_id, authority):
    app = worker.app
    if not app.state.settings.operating_verifier_trust_json:
        return None
    grants = app.state.operating_runtime_grants
    with grants.leases.session_factory() as session:
        event = session.get(AuditEventRow, authority.approval_id)
        if event is None or event.actor != DECISION_ISSUER:
            return None
        row = worker.dispatches.repository.lookup(session, workspace_id)
        binding = event.payload["payload"]["standing"]
        intent = RuntimeGrantIntent(
            policy_id=binding["policy_id"],
            receipt_id=binding["receipt_id"],
            repository_id=row.repository_id,
            runtime_run_id=row.runtime_run_id,
            base_sha=row.plan_json["base_sha"],
            expected_plan_hash=row.plan_json["plan_hash"],
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        )
        grant = grants.require_current_plan(
            session, actor, intent, binding["grant_plan_sha256"], "workspace.develop"
        )
    return GrantMonitor(app, actor, UseRuntimeGrant(**intent.model_dump(), grant_id=grant.grant_id))


def _queue_commit(worker, actor, workspace_id, authority, dispatch_id, monitor, preparation):
    native = worker.app.state.self_build_native_commit_service
    body = PreviewNativeCommit(
        preparation_command_id=preparation.command_id,
        inspection_approval_id=preparation.inspection_approval_id,
        expected_inspection_plan_hash=preparation.expected_inspection_plan_hash,
    )
    plan = native.preview(actor, workspace_id, body)
    command_id = "commit-" + dispatch_id
    approved = approve(
        native,
        actor,
        workspace_id,
        ApproveOperatingNativeCommit(
            **monitor.current.model_dump(),
            **body.model_dump(),
            command_id=command_id,
            expected_native_plan_hash=plan.plan_hash,
        ),
        standing_plan_sha256=monitor.grant.record.plan_sha256,
    )
    execution = ExecuteNativeCommit(
        **body.model_dump(),
        command_id=command_id,
        expected_plan_hash=plan.plan_hash,
        approval_id=approved.approval_id,
        worker_id=authority.worker_id,
        lease_token=authority.lease_token,
    )
    preview = native_queue.preview_commit(
        worker, actor, workspace_id, authority, dispatch_id, execution
    )
    selection = QueueDevelopmentCommit(
        authority=authority,
        execution_actor_id=actor.actor_id,
        execution=execution,
        validation_journal_id=preview.journal_id,
        validation_execution_plan_hash=preview.validation.execution_plan_hash,
    )
    return native_queue.enqueue(
        worker, None, actor, workspace_id, dispatch_id, selection, kind="commit"
    )


def _validation(worker, actor, workspace_id, authority, dispatch_id, monitor, selection):
    app = worker.app
    journal = getattr(app.state, "development_validation_journal_service", None)
    if journal is None:
        refuse("GIT_COMMIT_VALIDATION_UNAVAILABLE")
    native = app.state.self_build_native_commit_service
    command = selection.refs["command_id"]
    try:
        commit = NativeCommitJournal(native).read(actor, workspace_id, command)
    except DomainError as error:
        if error.code != "GIT_COMMIT_EXECUTION_NOT_FOUND":
            raise
        commit = None
    if commit is not None and commit.state != "checkpointed":
        return
    committed = commit is not None
    if (
        committed
        and native_queue.selected(
            worker,
            actor,
            workspace_id,
            authority,
            dispatch_id,
            "publication",
            allow_settled_publication=True,
        )
        is not None
    ):
        return
    expected = (
        journal.preview(actor, workspace_id).execution_plan_hash
        if committed
        else selection.validation_execution_plan_hash
    )
    approval = approve_policy_source_validation(
        app,
        actor,
        workspace_id,
        dispatch_id,
        ApproveOperatingSourceValidation(
            **monitor.current.model_dump(),
            queue_id=selection.queue_id,
            expected_execution_plan_hash=expected,
            committed_head=committed,
        ),
    )
    snapshot = journal.prepare(
        actor,
        workspace_id,
        JournalRequest(
            expected_plan_hash=expected,
            approval_id=approval.approval_id,
            worker_id=authority.worker_id,
            lease_token=authority.lease_token,
        ),
    )
    # Only the enrolled protected controller can supply physical validation.
    if not committed or snapshot.state != "finalized":
        return
    publication = getattr(app.state, "github_publication_service", None)
    if publication is None:
        if "github.draft" in monitor.grant.record.plan.uses:
            refuse("GITHUB_PUBLICATION_UNCONFIGURED")
        from app.development_agent.local_review import handoff

        return handoff(worker, actor, authority, selection, snapshot)
    plan = publication.preview(actor, workspace_id, command, snapshot.intent.journal_id)
    request = ApproveOperatingDraft(
        **monitor.current.model_dump(),
        command_id="draft-" + dispatch_id,
        native_command_id=command,
        validation_journal_id=snapshot.intent.journal_id,
        expected_publication_plan_hash=plan.plan_hash,
    )
    decision = publication.approve_under_policy(actor, workspace_id, request)
    execution = PublicationRequest(
        command_id=request.command_id,
        expected_plan_hash=plan.plan_hash,
        approval_id=decision["approval_id"],
        worker_id=authority.worker_id,
        lease_token=authority.lease_token,
    )
    body = QueueDevelopmentPublication(
        authority=authority,
        execution_actor_id=actor.actor_id,
        publication=AdvancePublication(plan=plan, execution=execution),
    )
    native_queue.enqueue(worker, None, actor, workspace_id, dispatch_id, body, kind="publication")


async def continue_owned(worker, actor, workspace_id, authority, root, dispatch_id):
    monitor = active_monitor(worker, actor, workspace_id, authority)
    if monitor is None or not worker.settings.worker_enabled:
        refuse("STANDING_AUTHORITY_DISABLED")
    if monitor.renewal_delay() <= 0:
        await asyncio.to_thread(monitor.renew)
    args = worker, actor, workspace_id, authority, dispatch_id
    with worker.dispatches.repository.sessions() as session:
        history = native_queue.history(worker, actor, root, dispatch_id, session)
    if any(item.queued_by != DECISION_ISSUER for item in history.values()):
        return
    selection = history.get("commit")
    if selection is None:
        if "git.commit" not in monitor.grant.record.plan.uses:
            refuse("OPERATING_NATIVE_COMMIT_DISABLED")
        service = OperatingDevelopment(worker.app)
        preparation = await service.prepare(
            actor, workspace_id, monitor.current, authority, dispatch_id
        )
        monitor = active_monitor(worker, actor, workspace_id, authority)
        selection = await monitor.run(_queue_commit, *args, monitor, preparation)
    else:
        native_queue.acknowledge(worker, actor, authority, selection)
        if "publication" in history:
            native_queue.acknowledge(worker, actor, authority, history["publication"])
    return await monitor.run(_validation, *args, monitor, selection)

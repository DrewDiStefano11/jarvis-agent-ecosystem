"""Explicit proposal execution with durable dispatch, native fences and no model tools."""

import asyncio
from contextlib import suppress
from contextvars import ContextVar
from datetime import UTC, datetime
from threading import Event

from sqlalchemy import select

from app.core.errors import DomainError
from app.db.models import DevelopmentWorkspaceRow, TaskLeaseRow
from app.development_agent.config import (
    development_router_enabled,
    development_routing,
    hosted_route_digest,
)
from app.development_agent.context import refuse
from app.development_agent.dispatch import DevelopmentDispatchService, protected_storage
from app.development_agent.proposals import DevelopmentProposalService
from app.development_agent.repository import DevelopmentAdmissionRow, DevelopmentDispatchRow
from app.model_providers.budget import TaskBudget
from app.model_providers.errors import ModelProviderError
from app.model_qualification.scheduled_routing import verify_coding_dispatch
from app.models.development_agent import DevelopmentProposal
from app.models.development_dispatch import DevelopmentAdmission, DevelopmentIteration
from app.models.source_mutation import ApplySourceMutation
from app.models.workspace_creation import CreateWorkspaceRequest, WorkspaceCreationRecord
from app.operating_cancellation import owned_task, run_native
from app.self_build.policy import digest
from app.self_improvement.schedule import resources_available
from app.source_mutation.service import SourceMutationService


def domain_failure_category(code):
    categories = {
        "DEVELOPMENT_PROVIDER_TIMEOUT": "timeout",
        "DEVELOPMENT_RESPONSE_INVALID": "malformed_provider_response",
        "DEVELOPMENT_BUDGET_EXHAUSTED": "budget_exceeded",
        "DEVELOPMENT_PROVIDER_CHANGED": "provider_configuration_failure",
        "DEVELOPMENT_CODING_QUALIFICATION_REQUIRED": "provider_configuration_failure",
        "DEVELOPMENT_EXECUTION_DISABLED": "provider_execution_disabled",
        "DEVELOPMENT_WORKER_DISABLED": "provider_execution_disabled",
        "DEVELOPMENT_WORKER_RESOURCE_BUSY": "budget_exceeded",
    }
    authority_codes = {
        "EMERGENCY_STOP_ACTIVE",
        "DEVELOPMENT_AUTHORITY_LOST",
        "DEVELOPMENT_OWNER_CHANGED",
        "DEVELOPMENT_ADMISSION_CONFLICT",
        "DEVELOPMENT_CHECKPOINT_REQUIRED",
        "DEVELOPMENT_CHECKPOINT_INVALID",
        "SELF_BUILD_CREATION_PERMISSION_DENIED",
        "SELF_BUILD_CREATION_OPERATOR_REQUIRED",
        "SELF_BUILD_CREATION_OWNER_INACTIVE",
    }
    return categories.get(code, "authority_lost" if code in authority_codes else "internal_error")


# A settled handoff consumes a whole worker poll without dispatching new work.
REVIEW_HANDOFF_CONFIRMED = object()


class DevelopmentExecutor:
    """Application-owned provider calls. Model output grants no filesystem authority."""

    def __init__(self, app, settings, router):
        self.app = app
        self.settings = settings
        self.router = router
        self.dispatches = DevelopmentDispatchService(app)
        self.proposals = DevelopmentProposalService(app)
        self.mutations = SourceMutationService(app)
        self.monitor_interval_seconds = 1.0
        self._worker_dispatch = ContextVar("development_worker_dispatch", default=False)
        self._native_stop = ContextVar("development_native_stop", default=None)

    def worker_authorize(self, root):
        if self._worker_dispatch.get() and (
            not self.settings.worker_enabled or not root.plan.limits.queued_for_worker
        ):
            refuse("DEVELOPMENT_WORKER_DISABLED")

    async def run_once(self, worker_id, actor):
        # Neither provider construction nor work reads occur by default.
        if not self.settings.worker_enabled:
            return None
        if not await asyncio.to_thread(resources_available, self.app.state.settings.data_directory):
            return None
        from app.development_agent.native_queue import confirm_review_handoffs

        # A previously recorded pause must survive loss of the provider or quota.
        if await asyncio.to_thread(confirm_review_handoffs, self, worker_id, actor):
            return REVIEW_HANDOFF_CONFIRMED
        self.enabled()
        from app.development_agent.standing_worker import admit_owned, continue_owned
        from app.operational_authorization import DECISION_ISSUER

        capacity_available = self.new_request_capacity()
        if capacity_available:
            await admit_owned(self, actor, worker_id)
        renewals = []
        deferrals = []
        with self.dispatches.repository.sessions() as session:
            rows = session.execute(
                select(DevelopmentAdmissionRow, DevelopmentWorkspaceRow, TaskLeaseRow)
                .join(
                    DevelopmentWorkspaceRow,
                    DevelopmentWorkspaceRow.task_id == DevelopmentAdmissionRow.task_id,
                )
                .join(TaskLeaseRow, TaskLeaseRow.task_id == DevelopmentAdmissionRow.task_id)
                .where(
                    DevelopmentWorkspaceRow.actor_id == actor.actor_id,
                    DevelopmentWorkspaceRow.worker_id == worker_id,
                    DevelopmentWorkspaceRow.state == "reserved",
                    TaskLeaseRow.worker_id == worker_id,
                    TaskLeaseRow.expires_at > datetime.now(UTC),
                )
                .order_by(DevelopmentWorkspaceRow.created_at, DevelopmentWorkspaceRow.id)
                .limit(9)
            ).all()
            if len(rows) > 8:
                refuse("DEVELOPMENT_WORKER_SCAN_LIMIT")
            selected = None
            for stored, workspace, lease in rows:
                try:
                    root = DevelopmentAdmission.model_validate(stored.payload)
                except ValueError:
                    refuse("DEVELOPMENT_RECORD_INVALID")
                if not root.plan.limits.queued_for_worker or root.plan.workspace_id != workspace.id:
                    continue
                try:
                    remaining = self.dispatches.remaining_seconds(root)
                except DomainError as error:
                    if error.code != "DEVELOPMENT_BUDGET_EXHAUSTED":
                        raise
                    # Expired work must not consume every poll or starve later
                    # approved development and ordinary native task work.
                    continue
                try:
                    creation = WorkspaceCreationRecord.model_validate(
                        workspace.creation_json["record"]
                    )
                except (ValueError, KeyError, TypeError):
                    refuse("DEVELOPMENT_RECORD_INVALID")
                if creation.state != "ready":
                    continue
                authority = CreateWorkspaceRequest(
                    inspection_id=creation.plan.inspection_id,
                    expected_plan_hash=creation.plan.plan_hash,
                    approval_id=creation.approval_id,
                    worker_id=worker_id,
                    lease_token=lease.lease_token,
                )
                try:
                    if root.approved_by == DECISION_ISSUER:
                        self.dispatches.acknowledge(actor, authority, workspace.id, root, root=True)
                    root = self.dispatches.admission(
                        actor, workspace.id, authority, advancing=False
                    )
                except DomainError as error:
                    if error.code != "SELF_BUILD_APPROVAL_REQUIRED" and not (
                        root.approved_by == DECISION_ISSUER
                        and error.code.startswith(("STANDING_", "OPERATING_"))
                    ):
                        raise
                    # Candidate-local approval expiry must not starve later
                    # native work. Never dispatch or renew this candidate.
                    continue
                command_id = "queued-" + root.plan.plan_hash
                dispatch_id = digest([root.plan.task_id, command_id])
                if session.get(DevelopmentDispatchRow, dispatch_id) is not None:
                    previous = self.dispatches.recover(actor, workspace.id, authority, dispatch_id)
                    if previous.failure is not None or previous.response is None:
                        # Never repeat uncertain physical calls or hot-loop on
                        # durable proposals already awaiting independent review.
                        continue
                    if previous.editing_binding is not None:
                        try:
                            if root.approved_by == DECISION_ISSUER:
                                handoff = await continue_owned(
                                    self, actor, workspace.id, authority, root, dispatch_id
                                )
                                if handoff is not None:
                                    return handoff
                            advanced = await self.native_call(
                                actor, workspace.id, authority, dispatch_id
                            )
                        except DomainError:
                            continue
                        if advanced is not None:
                            return advanced
                        seconds = min(
                            self.app.state.settings.autonomous_worker_lease_seconds, int(remaining)
                        )
                        expiry = lease.expires_at
                        if expiry.tzinfo is None:
                            expiry = expiry.replace(tzinfo=UTC)
                        if (
                            seconds >= 15
                            and (expiry - datetime.now(UTC)).total_seconds() < seconds / 2
                        ):
                            renewals.append(
                                (
                                    actor,
                                    workspace.id,
                                    authority,
                                    dispatch_id,
                                    root.plan.task_id,
                                    seconds,
                                )
                            )
                        continue
                elif not capacity_available:
                    continue
                try:
                    self.route(root)
                except DomainError as error:
                    if error.code != "DEVELOPMENT_PROVIDER_CHANGED":
                        raise
                    if not self.dispatches.route_deferral_recorded(
                        session, root.plan.task_id, root.plan.plan_hash
                    ):
                        deferrals.append((workspace.id, authority, root.plan.plan_hash))
                    continue
                selected = (workspace.id, authority, root.plan.selection, command_id)
                break
        if not self.settings.worker_enabled:
            return None
        for workspace_id, authority, plan_hash in deferrals:
            # The scan's read transaction is closed. Native authorization and
            # the exact admission are checked again before recording evidence.
            with suppress(DomainError):
                self.dispatches.defer_changed_route(actor, workspace_id, authority, plan_hash)
        for renewal in renewals:
            self._renew_waiting(*renewal)
        if selected is None:
            return None
        token = self._worker_dispatch.set(True)
        try:
            return await self.execute(actor, *selected)
        finally:
            self._worker_dispatch.reset(token)

    def _renew_waiting(self, actor, workspace_id, authority, dispatch_id, task_id, seconds):
        # The scan may have waited on other native work. Recheck under the lease
        # write lock so a stale candidate cannot prolong a revoked assignment.
        def guard(session):
            self.enabled()
            root, record = self.dispatches.check_in_session(
                actor, workspace_id, authority, dispatch_id, session
            )
            self.route(root)
            if not self.settings.worker_enabled or not root.plan.limits.queued_for_worker:
                refuse("DEVELOPMENT_WORKER_DISABLED")
            if root.plan.task_id != task_id or record.editing_binding is None:
                refuse("DEVELOPMENT_RECORD_INVALID")
            if self.dispatches.remaining_seconds(root) < seconds:
                refuse("DEVELOPMENT_BUDGET_EXHAUSTED")

        self.app.state.task_leases.renew_lease(
            task_id, authority.worker_id, authority.lease_token, seconds, commit_guard=guard
        )

    def enabled(self):
        application_settings = getattr(
            getattr(getattr(self, "app", None), "state", None), "settings", None
        )
        app = getattr(self, "app", None)
        state = getattr(app, "state", None)
        if (
            getattr(self.settings, "provider", None) == "verified"
            and state is not None
            and hasattr(state, "development_provider_settings")
            and hasattr(state, "model_router")
        ):
            from app.development_agent.config import refresh_development_router

            refresh_development_router(app)
        if not development_router_enabled(self.settings, self.router, application_settings):
            refuse("DEVELOPMENT_EXECUTION_DISABLED")

    def new_request_capacity(self):
        if self.settings.provider != "verified":
            return True
        provider = self.router.registry.get(self.settings.hosted_provider)
        return provider.free_eligible(self.settings.model)

    def route(self, root):
        self.enabled()
        requirements = development_routing(self.settings)
        limits = root.plan.limits
        pooled = (
            self.settings.provider == "local"
            and bool(self.settings.coding_profile_pool)
            and limits.coding_profile_sha256 is not None
        )
        if pooled:
            if (
                limits.coding_profile_sha256 not in self.settings.coding_profile_pool
                or limits.model.casefold().endswith(("-cloud", ":cloud"))
            ):
                refuse("DEVELOPMENT_PROVIDER_CHANGED")
            requirements.preferred_model = limits.model
        if (
            requirements.requested_provider != root.plan.limits.provider
            or requirements.preferred_model != root.plan.limits.model
            or self.router.retry.policy.maximum_attempts != 1
            or len(self.router.registry.list()) != 1
        ):
            refuse("DEVELOPMENT_PROVIDER_CHANGED")
        provider = self.router.registry.get(requirements.requested_provider)
        if (not pooled and provider.default_model != limits.model) or provider.is_local != (
            self.settings.provider == "local"
        ):
            refuse("DEVELOPMENT_PROVIDER_CHANGED")
        if (
            self.settings.provider == "local"
            and root.plan.limits.local_endpoint != provider.base_url
        ):
            refuse("DEVELOPMENT_PROVIDER_CHANGED")
        if (
            self.settings.provider == "verified"
            and root.plan.limits.hosted_route_digest != hosted_route_digest(provider)
        ):
            refuse("DEVELOPMENT_PROVIDER_CHANGED")
        requirements.provider_allowlist = frozenset({provider.name})
        return requirements

    def check(self, actor, workspace_id, authority, dispatch_id, *, advancing=True):
        self.enabled()
        root, record = self.dispatches.check(
            actor,
            workspace_id,
            authority,
            dispatch_id,
            advancing=advancing,
        )
        self.worker_authorize(root)
        self.route(root)
        return root, record

    async def monitor(self, actor, workspace_id, authority, dispatch_id, *, native=False):
        from app.development_agent.standing_worker import active_monitor

        monitor = active_monitor(self, actor, workspace_id, authority)
        while True:
            await asyncio.sleep(
                max(0.1, self.monitor_interval_seconds) if native else self.monitor_interval_seconds
            )
            if monitor is not None and monitor.renewal_delay() <= 0:
                await run_native(monitor.renew)
            if native:
                from app.development_agent.native_queue import renew_queued, review_paused

                try:
                    renew_queued(self, actor, workspace_id, authority, dispatch_id)
                except DomainError:
                    if review_paused(self, actor, workspace_id, authority):
                        return
                    raise
                continue
            root, _ = self.check(actor, workspace_id, authority, dispatch_id)

            def live(session, expected=root):
                current, _ = self.dispatches.check_in_session(
                    actor, workspace_id, authority, dispatch_id, session, advancing=True
                )
                if current != expected:
                    refuse("DEVELOPMENT_ADMISSION_CONFLICT")
                self.worker_authorize(current)
                self.dispatches.remaining_seconds(current)

            self.dispatches.repository.leases.renew_lease(
                root.plan.task_id,
                authority.worker_id,
                authority.lease_token,
                commit_guard=live,
            )

    async def native_call(self, actor, workspace_id, authority, dispatch_id):
        """One owned native thread; revocation waits for its actual settlement."""
        from app.development_agent.native_queue import advance_queued

        stopped = Event()
        token = self._native_stop.set(stopped)
        effect = owned_task(
            stopped,
            asyncio.to_thread(advance_queued, self, actor, workspace_id, authority, dispatch_id),
        )
        monitor = owned_task(
            stopped, self.monitor(actor, workspace_id, authority, dispatch_id, native=True)
        )
        try:
            done, _ = await asyncio.wait((effect, monitor), return_when=asyncio.FIRST_COMPLETED)
            if effect in done:
                return effect.result()
            stopped.set()
            result = await asyncio.shield(effect)
            # A proven review handoff may intentionally remove the lease while
            # the same thread finishes pause confirmation. Preserve real receipts
            # and lost-ack exceptions; never start another effect here.
            if result is not None:
                return result
            monitor.result()
            return None
        except asyncio.CancelledError:
            stopped.set()
            while not effect.done():
                try:
                    await asyncio.shield(effect)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            raise
        finally:
            stopped.set()
            if not monitor.done():
                monitor.cancel()
            try:
                await asyncio.gather(monitor, return_exceptions=True)
            finally:
                self._native_stop.reset(token)

    async def call(self, actor, workspace_id, authority, record, root):
        timeout = min(
            self.settings.timeout_seconds,
            self.dispatches.remaining_seconds(root),
            record.reservation.request.timeout_seconds,
        )
        request = record.reservation.request.model_copy(deep=True)

        async def before_dispatch(provider_name, model):
            live_root, _ = self.check(
                actor, workspace_id, authority, record.reservation.dispatch_id
            )
            if (
                provider_name != live_root.plan.limits.provider
                or model != live_root.plan.limits.model
            ):
                refuse("DEVELOPMENT_PROVIDER_CHANGED")
            if self._worker_dispatch.get() and not await asyncio.to_thread(
                resources_available, self.app.state.settings.data_directory
            ):
                refuse("DEVELOPMENT_WORKER_RESOURCE_BUSY")
            evidence = live_root.plan.improvement_evidence
            limits = live_root.plan.limits
            if (
                (evidence is not None and evidence.reviewed_plan is not None)
                or limits.coding_profile_sha256
                or getattr(limits, "coding_qualification_sha256", None)
            ):
                await verify_coding_dispatch(
                    self.app.state.settings,
                    self.router,
                    limits,
                    provider_name,
                    model,
                    app=self.app,
                )
            # Authority can change during either the resource or qualification check.
            self.check(actor, workspace_id, authority, record.reservation.dispatch_id)

        # Keep the exact stored request; this outer deadline can only shorten execution.
        provider = asyncio.create_task(
            self.router.execute(
                request=request,
                requirements=self.route(root),
                before_dispatch=before_dispatch,
                budget=TaskBudget(
                    maximum_requests=1, maximum_output_tokens=request.max_output_tokens
                ),
            )
        )
        stopped = Event()
        monitor = owned_task(
            stopped, self.monitor(actor, workspace_id, authority, record.reservation.dispatch_id)
        )
        try:
            done, _ = await asyncio.wait(
                (provider, monitor),
                timeout=timeout,
                return_when=asyncio.FIRST_COMPLETED,
            )
            if monitor in done:
                monitor.result()
                refuse("DEVELOPMENT_AUTHORITY_LOST")
            if provider not in done:
                refuse("DEVELOPMENT_PROVIDER_TIMEOUT")
            response = provider.result()
            self.check(actor, workspace_id, authority, record.reservation.dispatch_id)
            return response
        finally:
            stopped.set()
            # Supported adapters propagate cancellation and close their owned HTTP streams.
            for task in (provider, monitor):
                if not task.done():
                    task.cancel()
            await asyncio.gather(provider, monitor, return_exceptions=True)

    def failure(self, actor, workspace_id, authority, dispatch_id, category):
        # When stop/RBAC/lease/run authority has already been revoked, the native
        # reservation checkpoint remains the durable uncertain recovery position.
        with suppress(DomainError):
            self.dispatches.record_failure(actor, workspace_id, authority, dispatch_id, category)

    def iteration(self, actor, record, editing):
        from app.source_mutation.history import MutationHistoryReader
        from app.source_mutation.repository import SourceMutationRow

        state = "awaiting_source_approval"
        with self.dispatches.repository.sessions() as session:
            exists = session.get(SourceMutationRow, editing.record_id) is not None
        if exists:
            history = MutationHistoryReader(self.app).read(actor, editing.record_id)
            state = (
                "mutation_recorded"
                if (
                    history.record.state == "complete"
                    and history.native_checkpoint_present
                    and history.journal_checkpoint_acknowledged
                )
                else "source_recovery_required"
            )
        context = record.reservation.context
        return DevelopmentIteration(
            task_id=context.task_id,
            runtime_run_id=context.runtime_run_id,
            attempt_id=context.runtime_attempt_id,
            workspace_id=context.workspace_id,
            dispatch_id=record.reservation.dispatch_id,
            ordinal=record.reservation.ordinal,
            provider=record.response.provider,
            requested_model=record.reservation.request.model,
            actual_model=record.response.model,
            context_hash=context.context_hash,
            response_digest=digest(record.response.model_dump(mode="json")),
            editing_record_id=editing.record_id,
            editing_plan_hash=editing.plan.plan_hash,
            state=state,
        )

    def plan(self, actor, workspace_id, authority, record):
        root, current = self.check(
            actor, workspace_id, authority, record.reservation.dispatch_id, advancing=False
        )
        if current.editing_binding is not None:
            current, editing = self.dispatches.editing(
                actor, workspace_id, authority, current.reservation.dispatch_id
            )
            return self.iteration(actor, current, editing)
        root, current = self.check(actor, workspace_id, authority, record.reservation.dispatch_id)
        command = self.dispatches.plan_command(current.reservation.dispatch_id)
        identifier = digest(["source-edit-plan-v1", actor.actor_id, command])
        try:
            # Recover a source-plan commit that preceded the binding checkpoint.
            editing = self.proposals.plans.read(actor, identifier)
        except DomainError as error:
            if error.code != "SOURCE_EDIT_PLAN_NOT_FOUND":
                raise
            editing = None
        if editing is None:
            proposal = DevelopmentProposal.model_validate_json(current.response.content)

            def commit_guard(session):
                self.enabled()
                live_root, live_record = self.dispatches.check_in_session(
                    actor,
                    workspace_id,
                    authority,
                    current.reservation.dispatch_id,
                    session,
                    advancing=True,
                )
                self.route(live_root)
                if live_record.response != current.response:
                    refuse("DEVELOPMENT_DISPATCH_CONFLICT")

            with self.dispatches.repository.sessions() as session:
                baseline = self.dispatches.correction_baseline(session, root)
            editing = self.proposals.persist(
                actor,
                workspace_id,
                authority,
                current.reservation.context.selection,
                command,
                proposal,
                allow_delete=root.plan.limits.allow_delete,
                commit_guard=commit_guard,
                baseline=baseline,
                publication_source=root.plan.publication_source,
                repair_selection=root.plan.repair_selection,
                expected_native_context_hash=current.reservation.context.context_hash,
            )
        self.check(actor, workspace_id, authority, current.reservation.dispatch_id)
        current = self.dispatches.bind_editing(
            actor,
            workspace_id,
            authority,
            current.reservation.dispatch_id,
            editing.record_id,
        )
        return self.iteration(actor, current, editing)

    async def execute(self, actor, workspace_id, authority, selection, command_id):
        # Configuration/route checks precede reservation and every provider operation.
        self.enabled()
        root = self.dispatches.admission(actor, workspace_id, authority, advancing=False)
        self.worker_authorize(root)
        self.route(root)
        dispatch_id = digest([root.plan.task_id, command_id])
        try:
            record = self.dispatches.recover(actor, workspace_id, authority, dispatch_id)
        except DomainError as error:
            if error.code != "DEVELOPMENT_DISPATCH_REQUIRED":
                raise
            record = None
        from app.development_agent.standing_worker import active_monitor
        from app.operational_authorization import DECISION_ISSUER

        async def measured(operation, *args):
            if root.approved_by != DECISION_ISSUER:
                return operation(*args)
            monitor = active_monitor(self, actor, workspace_id, authority)
            if monitor is None:
                refuse("STANDING_AUTHORITY_DISABLED")
            return await monitor.run(operation, *args)

        if record is not None and record.response is not None:
            return await measured(self.plan, actor, workspace_id, authority, record)
        if record is None and not self.new_request_capacity():
            refuse("DEVELOPMENT_EXECUTION_DISABLED")
        record, fresh = await measured(
            self.dispatches.reserve, actor, workspace_id, authority, selection, command_id
        )
        if not fresh:
            if record.failure is not None or record.response is None:
                refuse("DEVELOPMENT_DISPATCH_OUTCOME_UNKNOWN")
            return await measured(self.plan, actor, workspace_id, authority, record)
        failure_code = None
        failure_category = None
        try:
            root, record = self.check(
                actor, workspace_id, authority, record.reservation.dispatch_id
            )
            response = await self.call(actor, workspace_id, authority, record, root)
            self.enabled()
            self.worker_authorize(root)
            record = self.dispatches.receive(
                actor, workspace_id, authority, record.reservation.dispatch_id, response
            )
        except asyncio.CancelledError:
            self.failure(
                actor, workspace_id, authority, record.reservation.dispatch_id, "cancelled"
            )
            raise
        except ModelProviderError as error:
            failure_category = error.category.value
            failure_code = "DEVELOPMENT_PROVIDER_FAILED"
        except DomainError as error:
            failure_category = domain_failure_category(error.code)
            failure_code = error.code
        except Exception:
            failure_category = "internal_error"
            failure_code = "DEVELOPMENT_PROVIDER_FAILED"
        if failure_code is not None:
            self.failure(
                actor, workspace_id, authority, record.reservation.dispatch_id, failure_category
            )
            # Raise outside handlers so provider bodies/credentials/SQL are not chained.
            refuse(failure_code)
        return await measured(self.plan, actor, workspace_id, authority, record)

    def apply_approved(self, actor, workspace_id, authority, dispatch_id, request):
        self.enabled()
        _, record = self.check(actor, workspace_id, authority, dispatch_id, advancing=False)
        request = ApplySourceMutation.model_validate(
            request.model_dump(mode="json", warnings=False)
        )
        if (
            record.editing_binding is None
            or request.editing_record_id != record.editing_binding.editing_record_id
            or request.worker_id != authority.worker_id
            or request.lease_token != authority.lease_token
        ):
            refuse("DEVELOPMENT_MUTATION_LINEAGE_INVALID")
        # Existing mutation service rechecks independent exact-plan approval,
        # ownership, original source, leases/checkpoints and emergency stop.
        return self.mutations.apply(actor, request)

    def handoff(self, actor, workspace_id, authority, dispatch_id, request):
        """Compose authoritative merged native readers; never claim validation passed."""
        from app.models.development_handoff import DevelopmentHandoff
        from app.source_mutation.history import MutationHistoryReader
        from app.source_mutation.inspection import MutationInspector

        self.check(actor, workspace_id, authority, dispatch_id, advancing=False)
        record, editing = self.dispatches.editing(actor, workspace_id, authority, dispatch_id)
        request = ApplySourceMutation.model_validate(
            request.model_dump(mode="json", warnings=False)
        )
        if (
            request.editing_record_id != editing.record_id
            or request.worker_id != authority.worker_id
            or request.lease_token != authority.lease_token
        ):
            refuse("DEVELOPMENT_MUTATION_LINEAGE_INVALID")
        history = MutationHistoryReader(self.app).read(actor, editing.record_id)
        native = MutationInspector(self.app).verify_artifacts(actor, request)
        if native.source_inspection.code_state != editing.plan.expected_code_state:
            refuse("DEVELOPMENT_SOURCE_STATE_CONFLICT")
        self.check(actor, workspace_id, authority, dispatch_id, advancing=False)
        return DevelopmentHandoff(
            iteration=self.iteration(actor, record, editing),
            source_history=history,
            native_source=native,
            requested_validation=editing.plan.validation_plan,
        )

    @protected_storage
    def prepare_commit(self, actor, workspace_id, authority, dispatch_id, mutation, request):
        """Checkpoint approved preparation for this exact mutation; never create a commit."""
        from app.models.git_commit_authorization import PrepareNativeCommitRequest
        from app.self_build.applied_source import AppliedSourceCommitService

        self.enabled()
        _, before = self.check(actor, workspace_id, authority, dispatch_id, advancing=False)
        _, editing = self.dispatches.editing(actor, workspace_id, authority, dispatch_id)
        request = PrepareNativeCommitRequest.model_validate(
            request.model_dump(mode="json", warnings=False)
        )
        if (
            request.source_edit_record_id != editing.record_id
            or request.worker_id != authority.worker_id
            or request.lease_token != authority.lease_token
            or request.selection
            != tuple(sorted(change.path for change in editing.plan.expected_code_state.changes))
        ):
            refuse("DEVELOPMENT_COMMIT_LINEAGE_INVALID")
        # Existing handoff authenticates original mutation approval/checkpoints
        # and current bytes. Request metadata and iteration state grant nothing.
        handoff = self.handoff(actor, workspace_id, authority, dispatch_id, mutation)
        result = AppliedSourceCommitService(self.app).bind(actor, workspace_id, request)
        _, after = self.check(actor, workspace_id, authority, dispatch_id, advancing=False)
        source = result.source_evidence
        if (
            after != before
            or source.editing_record_id != handoff.iteration.editing_record_id
            or source.editing_plan_hash != handoff.iteration.editing_plan_hash
            or source.mutation_operation_id != handoff.source_history.record.operation_id
            or source.mutation_checkpoint_id != handoff.source_history.record.checkpoint_id
        ):
            refuse("DEVELOPMENT_COMMIT_LINEAGE_INVALID")
        return result

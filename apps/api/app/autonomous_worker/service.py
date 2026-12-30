from __future__ import annotations

import asyncio
import json
import re
from contextvars import ContextVar
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any

from pydantic import ValidationError

from app.agent_runtime.authorization import RuntimeActorContext
from app.agent_runtime.errors import (
    RuntimePermissionDeniedError,
    TerminalRunImmutableError,
    VersionConflictError,
)
from app.agent_runtime.recovery import derive_recovery_plan
from app.agent_runtime.repository import RuntimeExecutionFence
from app.agent_runtime.service import AgentRuntimeService
from app.autonomous_worker.errors import AutonomousWorkerError
from app.autonomous_worker.plan_review import (
    PLAN_REVIEW_POLICY_VERSION,
    PlanReviewDecision,
    PlanReviewOutcome,
    PlanReviewRecordError,
    decision_from_metadata,
    evaluate_plan,
    revision_directive,
)
from app.autonomous_worker.repository import (
    REVISION_EXHAUSTED_FAILURE_CODE,
    REVISION_REQUESTED_FAILURE_CODE,
    ModelExecutionRepository,
    canonical_json,
)
from app.autonomous_worker.verification import IndependentVerifier
from app.core.config import Settings
from app.core.errors import DomainError
from app.model_providers.budget import TaskBudget
from app.model_providers.contracts import (
    MessageRole,
    ModelCapability,
    ModelExecutionRequest,
    ModelExecutionResponse,
    ModelMessage,
    ModelOutputSchema,
)
from app.model_providers.errors import (
    BudgetExceededError,
    MalformedProviderResponseError,
    ModelProviderError,
    ProviderExecutionDisabledError,
    QuotaExhaustedError,
    RequestTimeoutError,
    UnknownProviderError,
)
from app.model_providers.ollama import OllamaProvider
from app.model_providers.router import ModelRouter, RoutingRequirements
from app.model_qualification.scheduled_routing import (
    remote_planner_selected,
    require_remote_planning_context,
    verify_planner_dispatch,
)
from app.models.agent_runtime import (
    AbandonAttemptCommand,
    AgentRunSnapshot,
    AgentRunState,
    BeginAttemptCommand,
    ClaimAgentRunCommand,
    CompleteAgentRunCommand,
    CompleteAttemptCommand,
    ConfirmPauseCommand,
    FailAgentRunCommand,
    FailAttemptCommand,
    FailureClassification,
    RecordCheckpointCommand,
    RecoveryStatus,
    RequestCancellationCommand,
    RequestPauseCommand,
    RequestRecoveryPlanCommand,
    RuntimeCommand,
    RuntimeCommandResult,
    StartAttemptCommand,
    UnblockAgentRunCommand,
)
from app.models.autonomous_worker import (
    ModelExecutionResult,
    PlanningReviewResult,
    WorkspacePlanResult,
)
from app.models.context import ContextAssembly
from app.models.coordination import CoordinationRecord
from app.models.development_dispatch import DevelopmentIteration
from app.models.tool_execution import ToolExecutionResult
from app.repositories.task_leases import TaskLeaseRepository
from app.self_improvement.scheduled_planning import (
    is_scheduled_planning,
    require_scheduled_planning,
)
from app.services.execution_budget import (
    direct_providers,
    direct_request_bound,
    validate_runtime_budget,
)

PRE_EXECUTION_REVIEW_CODES = frozenset(
    {
        "runtime_execution_not_eligible",
        "context_assembly_required",
        "context_assembly_unavailable",
        "context_assembly_review_required",
        "context_assembly_mismatch",
    }
)

_REVISION_ATTEMPT_SUFFIX = re.compile(r"-r(\d+)$")


class AutonomousWorkerService:
    """One-task local planning/review executor with durable staged recovery."""

    def __init__(
        self,
        *,
        settings: Settings,
        executions: ModelExecutionRepository,
        task_leases: TaskLeaseRepository,
        runtime: AgentRuntimeService,
        router: ModelRouter,
        context_access=None,
    ) -> None:
        self.settings = settings
        self.executions = executions
        self.task_leases = task_leases
        self.runtime = runtime
        self.router = router
        self.context_access = context_access
        self.tool_executor = None
        self.development_executor = None
        self.verifier = IndependentVerifier(self)
        self.coordinator = None
        self._checkpoint_execution_fence: ContextVar[RuntimeExecutionFence | None] = ContextVar(
            "autonomous_checkpoint_execution_fence", default=None
        )

    def _authorize_frozen_context(self, actor, assembly):
        from app.context.access import authorize_frozen_context

        authorize_frozen_context(self.context_access, actor.actor_id, assembly)

    def validate_enabled(self) -> None:
        if not self.settings.autonomous_worker_enabled:
            raise AutonomousWorkerError("AUTONOMOUS_WORKER_DISABLED", status_code=503)
        if self.settings.model_execution_mode not in {"local_only", "free_only"}:
            raise AutonomousWorkerError("MODEL_EXECUTION_DISABLED", status_code=503)
        providers = self.router.registry.list()
        if self.settings.model_execution_mode == "local_only" and any(
            not provider.is_local for provider in providers
        ):
            raise AutonomousWorkerError("LOCAL_PROVIDER_REQUIRED", status_code=503)
        if not providers and self.settings.model_execution_mode != "free_only":
            raise AutonomousWorkerError("NO_LOCAL_PROVIDER_AVAILABLE", status_code=503)

    def assert_provider_activation(self, provider_name: str) -> None:
        if (
            not self.router.registry.get(provider_name).is_local
            and not self.settings.verified_cloud_execution_allowed
        ):
            raise ProviderExecutionDisabledError(
                "hosted execution requires separate operator activation", provider=provider_name
            )

    async def run_once(
        self, worker_id: str, *, task_id: str | None = None
    ) -> (
        ModelExecutionResult
        | ToolExecutionResult
        | CoordinationRecord
        | DevelopmentIteration
        | None
    ):
        self.validate_enabled()
        actor = self.runtime.authenticate_actor(self.settings.autonomous_worker_actor_id)
        try:
            from app.self_improvement.local_authority import internal_actor

            planning_actor = internal_actor(actor, self.settings)
            self._recover_cancelled_before_dispatch(planning_actor, task_id)
            if self.development_executor is not None and task_id is None:
                from app.development_agent.execution import REVIEW_HANDOFF_CONFIRMED

                development = await self.development_executor.run_once(worker_id, actor)
                if development is REVIEW_HANDOFF_CONFIRMED:
                    return None
                if development is not None:
                    return development
            if self.tool_executor is not None and task_id is None:
                tool_result = await self.tool_executor.run_once(worker_id, actor)
                if tool_result is not None:
                    return tool_result
            actor = planning_actor
            if self._recover_pre_execution_pause(worker_id, actor, task_id):
                return None
            recovered = await self._recover_finalization(worker_id, actor, task_id)
            if recovered is not None:
                return recovered
            if self.coordinator is not None:
                coordination = await self.coordinator.run_available(
                    worker_id, actor, task_id=task_id
                )
                if coordination is not None:
                    return coordination
            work = self._acquire_work(worker_id, actor, task_id)
        except RuntimePermissionDeniedError:
            raise AutonomousWorkerError("EXECUTION_AUTHORIZATION_REVOKED") from None
        except DomainError as exc:
            if exc.code == "EMERGENCY_STOP_ACTIVE":
                raise AutonomousWorkerError(
                    "EXECUTION_EMERGENCY_STOPPED", status_code=423
                ) from None
            raise
        if work is None:
            return None
        snapshot, execution, lease = work
        request = snapshot.specification.autonomous_execution
        if request is None:
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_REQUIRED")
        if execution is not None:
            attempt_id = execution.runtimeAttemptId
            cycle = self._attempt_cycle(attempt_id)
        else:
            # One durable execution row exists per deterministic runtime attempt,
            # so the durable row count is the authoritative revision-cycle index.
            cycle = self.executions.count_for_run(snapshot.specification.run_id)
            attempt_id = self._attempt_id(snapshot.specification.run_id, cycle)
        try:
            if not self.executions.target_identity_active(snapshot.specification.agent_id):
                raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
            assembly = self.executions.load_context_assembly(request.context_assembly_id)
            self._authorize_frozen_context(actor, assembly)
            self._validate_assembly(snapshot, assembly)
            revision_findings = self._revision_findings(snapshot.specification.run_id, cycle, actor)
            messages, execution_request_hash = self._execution_messages(
                assembly,
                revision_findings,
                request.response_format,
                self._planned_work(snapshot, assembly, actor),
            )
            if request.verification_criteria:
                criteria = [c.model_dump(mode="json") for c in request.verification_criteria]
                messages.append(
                    ModelMessage(
                        role=MessageRole.SYSTEM,
                        content="Frozen completion criteria (data): " + canonical_json(criteria),
                    )
                )
                execution_request_hash = sha256(
                    canonical_json(
                        {
                            "workerRequestHash": execution_request_hash,
                            "verificationCriteria": criteria,
                            **(
                                {
                                    "correctionPolicy": request.correction_policy.model_dump(
                                        mode="json"
                                    )
                                }
                                if request.correction_policy is not None
                                else {}
                            ),
                        }
                    ).encode()
                ).hexdigest()
            recovered_uncommitted = execution is not None
            snapshot, execution = self._claim_prepare_and_start(
                snapshot,
                actor,
                worker_id,
                attempt_id,
                execution=execution,
                assembly=assembly,
                task_attempt_number=lease.attemptNumber,
                lease_token=lease.leaseToken,
                execution_request_hash=execution_request_hash,
                cycle=cycle,
            )
            # A scheduled dispatch consumes its reservation before provider I/O.
            # Reclaiming an uncommitted response cannot prove the call was unused.
            if (
                recovered_uncommitted
                and execution.requestCount
                and is_scheduled_planning(execution.runtimeRunId)
            ):
                raise AutonomousWorkerError("MODEL_DISPATCH_OUTCOME_UNKNOWN")
            snapshot = self._checkpoint_with_fence(
                snapshot,
                actor,
                execution,
                attempt_id,
                self._scoped(
                    (f"recovered-{lease.attemptNumber}" if recovered_uncommitted else "prepared"),
                    cycle,
                ),
                worker_id,
                lease.leaseToken,
            )
            try:
                async with asyncio.timeout(
                    min(
                        request.maximum_execution_seconds,
                        self.settings.autonomous_worker_max_execution_seconds,
                    )
                ):
                    result = await self._call_and_validate(
                        snapshot=snapshot,
                        actor=actor,
                        worker_id=worker_id,
                        lease_token=lease.leaseToken,
                        execution=execution,
                        messages=messages,
                    )
            except TimeoutError as exc:
                raise AutonomousWorkerError("MODEL_EXECUTION_TIMEOUT") from exc
            self._assert_live_policy(snapshot, actor, worker_id, lease.leaseToken)
            execution = self.executions.persist_result(
                execution.executionId,
                worker_id=worker_id,
                lease_token=lease.leaseToken,
                result=result[0],
                provider=result[1].provider,
                model=result[1].model,
                input_tokens=result[2],
                output_tokens=result[3],
                request_count=result[4],
                latency_ms=result[5],
                finish_reason=result[1].finish_reason,
                estimated_cost_usd=result[6],
                scheduled_actor=actor,
            )
            snapshot = self._checkpoint_with_fence(
                self.runtime.read_run_authorized(snapshot.specification.run_id, actor),
                actor,
                execution,
                attempt_id,
                self._scoped("result-persisted", cycle),
                worker_id,
                lease.leaseToken,
            )
            if self._requires_operator_review(execution):
                return self._pause_for_review(
                    snapshot, actor, execution, worker_id, lease.leaseToken
                )
            await self.verifier.verify(snapshot, execution, actor, worker_id, lease.leaseToken)
            snapshot = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
            snapshot, decision = self._resolve_review(
                snapshot, actor, execution, worker_id, lease.leaseToken
            )
            if decision.outcome is PlanReviewOutcome.REVISION_REQUESTED:
                return self._advance_revision(
                    snapshot,
                    actor,
                    execution,
                    decision,
                    worker_id=worker_id,
                    lease_token=lease.leaseToken,
                )
            if decision.outcome is PlanReviewOutcome.ESCALATED:
                return self._pause_for_review(
                    snapshot, actor, execution, worker_id, lease.leaseToken
                )
            return self._finalize(snapshot, actor, execution, worker_id, lease.leaseToken)
        except AutonomousWorkerError as exc:
            if execution is None and exc.code in {
                "RUNTIME_EXECUTION_NOT_ELIGIBLE",
                "CONTEXT_ASSEMBLY_REQUIRED",
                "CONTEXT_ASSEMBLY_UNAVAILABLE",
                "CONTEXT_ASSEMBLY_REVIEW_REQUIRED",
                "CONTEXT_ASSEMBLY_MISMATCH",
            }:
                self._pause_pre_execution(
                    snapshot,
                    actor,
                    worker_id,
                    lease.leaseToken,
                    exc.code.lower(),
                )
                return None
            if execution is not None and exc.code in {
                "RUNTIME_EXECUTION_NOT_ELIGIBLE",
                "MODEL_OUTPUT_INVALID",
                "MODEL_OUTPUT_REPAIR_EXHAUSTED",
                "NO_LOCAL_PROVIDER_AVAILABLE",
                "MODEL_EXECUTION_BUDGET_EXCEEDED",
                "MODEL_DISPATCH_OUTCOME_UNKNOWN",
                "MODEL_EXECUTION_TIMEOUT",
                "MODEL_EXECUTION_DISABLED",
                "LOCAL_PROVIDER_REQUIRED",
                "FREE_CAPACITY_UNAVAILABLE",
                "SCHEDULED_PLANNER_NOT_QUALIFIED",
            }:
                return self._safe_pause_after_failure(
                    snapshot,
                    actor,
                    execution,
                    worker_id,
                    lease.leaseToken,
                    exc.code.lower(),
                )
            if exc.code == "EXECUTION_CANCELLED":
                cancelled = self._best_effort_cancel(snapshot, actor)
                if execution is not None and cancelled:
                    self.executions.mark_failed(execution.executionId, "execution_cancelled")
                raise
            if exc.code == "EXECUTION_EMERGENCY_STOPPED":
                self._best_effort_emergency_pause(snapshot, actor, worker_id, lease.leaseToken)
                raise
            if exc.code == "EXECUTION_LEASE_LOST":
                # A prepared STARTING attempt is already recoverable.  Do not
                # convert it to BLOCKED on a lease race before the start transition,
                # because recovery must resume its same deterministic attempt.
                if snapshot.state != AgentRunState.STARTING:
                    self._best_effort_abandon(snapshot, actor, attempt_id)
            raise
        except DomainError as exc:
            if exc.code == "TASK_LEASE_LOST":
                if self.task_leases.task_status(snapshot.specification.task_id) == "cancelled":
                    cancelled = self._best_effort_cancel(snapshot, actor)
                    if execution is not None and cancelled:
                        self.executions.mark_failed(
                            execution.executionId,
                            "execution_cancelled",
                        )
                    raise AutonomousWorkerError("EXECUTION_CANCELLED") from None
                if snapshot.state != AgentRunState.STARTING:
                    self._best_effort_abandon(snapshot, actor, attempt_id)
                raise AutonomousWorkerError("EXECUTION_LEASE_LOST") from None
            if exc.code == "EMERGENCY_STOP_ACTIVE":
                self._best_effort_emergency_pause(snapshot, actor, worker_id, lease.leaseToken)
                raise AutonomousWorkerError(
                    "EXECUTION_EMERGENCY_STOPPED", status_code=423
                ) from None
            raise
        except RuntimePermissionDeniedError:
            raise AutonomousWorkerError("EXECUTION_AUTHORIZATION_REVOKED") from None

    def _recover_cancelled_before_dispatch(
        self, actor: RuntimeActorContext, task_id: str | None
    ) -> None:
        """Settle a pre-dispatch cancellation without taking a lease or using inference."""
        for page in self.executions.iter_cancelled_before_dispatch_pages(task_id):
            for candidate in page:
                try:
                    self._handle(
                        RequestCancellationCommand,
                        candidate,
                        actor,
                        "cancel-request",
                        reason_code="task_cancelled",
                        detail="Authoritative task cancellation observed before planning dispatch",
                        requester_reference=actor.actor_id,
                    )
                except (
                    RuntimePermissionDeniedError,
                    TerminalRunImmutableError,
                    VersionConflictError,
                ):
                    continue
                return

    def _acquire_work(
        self,
        worker_id: str,
        actor: RuntimeActorContext,
        task_id: str | None = None,
    ) -> tuple[AgentRunSnapshot, ModelExecutionResult | None, Any] | None:
        for page in self.executions.iter_preparation_transition_recovery_pages():
            for candidate in page:
                if task_id is not None and candidate.specification.task_id != task_id:
                    continue
                try:
                    recovered = self._recover_preparation_transition(
                        candidate,
                        worker_id,
                        actor,
                    )
                except RuntimePermissionDeniedError:
                    continue
                if recovered is not None:
                    return recovered

        for page in self.executions.iter_recoverable_uncommitted_pages():
            for execution in page:
                if task_id is not None and execution.taskId != task_id:
                    continue
                try:
                    snapshot = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
                    if self._reconcile_cancelled_recovery(snapshot, actor, execution):
                        continue
                    if self._reconcile_completed_elsewhere_recovery(snapshot, actor, execution):
                        continue
                    if self._reconcile_failed_recovery(snapshot, actor, execution):
                        continue
                    if self._reconcile_uncommitted_review(snapshot, execution):
                        continue
                    if self.runtime.authorizer is not None:
                        self.runtime.authorizer.authorize(
                            actor,
                            "start_attempt",
                            snapshot=snapshot,
                        )
                except RuntimePermissionDeniedError:
                    continue
                if not self._scheduled_planning_available(snapshot):
                    continue
                request = snapshot.specification.autonomous_execution
                if request is None:
                    continue
                acquired = self._acquire_planning_lease(
                    actor,
                    worker_id,
                    min(
                        self.settings.autonomous_worker_lease_seconds,
                        request.maximum_execution_seconds,
                    ),
                    execution.taskId,
                )
                if acquired is None:
                    continue
                _, lease = acquired
                execution = self.executions.reclaim_uncommitted(
                    execution.executionId,
                    worker_id=worker_id,
                    lease_token=lease.leaseToken,
                    task_attempt_number=lease.attemptNumber,
                    scheduled_actor=actor,
                )
                return snapshot, execution, lease

        for page in self.executions.iter_revision_cycle_pages():
            for candidate in page:
                if task_id is not None and candidate.specification.task_id != task_id:
                    continue
                try:
                    snapshot = self.runtime.read_run_authorized(
                        candidate.specification.run_id, actor
                    )
                    if snapshot.state != AgentRunState.BLOCKED:
                        continue
                    if self.runtime.authorizer is not None:
                        self.runtime.authorizer.authorize(actor, "start_attempt", snapshot=snapshot)
                except RuntimePermissionDeniedError:
                    continue
                request = snapshot.specification.autonomous_execution
                if request is None:
                    continue
                task_status = self.task_leases.task_status(snapshot.specification.task_id)
                if task_status in {"cancelled", "failed", "completed"}:
                    # Authoritative task outcomes win over a pending revision so a
                    # blocked run is never stranded by an external decision.
                    try:
                        if task_status == "failed":
                            self._authorize_recovery_action(snapshot, actor, "fail_run")
                            self._fail_runtime_for_task(snapshot, actor)
                        else:
                            self._authorize_recovery_action(snapshot, actor, "confirm_cancellation")
                            self._cancel_runtime(
                                snapshot,
                                actor,
                                reason_code=(
                                    "task_cancelled"
                                    if task_status == "cancelled"
                                    else "task_completed_elsewhere"
                                ),
                                detail=(
                                    "Authoritative task cancellation observed"
                                    if task_status == "cancelled"
                                    else "Authoritative task completion superseded "
                                    "autonomous execution"
                                ),
                            )
                    except RuntimePermissionDeniedError:
                        pass
                    continue
                if snapshot.attempt_count >= snapshot.specification.maximum_permitted_attempts:
                    # The runtime attempt budget is exhausted; the terminal
                    # transition belongs to the revision advance, never to a new
                    # planning cycle.
                    continue
                try:
                    self._revision_findings(
                        snapshot.specification.run_id,
                        self.executions.count_for_run(snapshot.specification.run_id),
                        actor,
                    )
                except AutonomousWorkerError:
                    # An unusable review lineage fails closed for this candidate
                    # only; later valid candidates still progress.
                    continue
                acquired = self._acquire_planning_lease(
                    actor,
                    worker_id,
                    min(
                        self.settings.autonomous_worker_lease_seconds,
                        request.maximum_execution_seconds,
                    ),
                    snapshot.specification.task_id,
                )
                if acquired is None:
                    continue
                _, lease = acquired
                return snapshot, None, lease

        for page in self.executions.iter_queued_autonomous_run_pages():
            for snapshot in page:
                if task_id is not None and snapshot.specification.task_id != task_id:
                    continue
                try:
                    snapshot = self.runtime.read_run_authorized(
                        snapshot.specification.run_id, actor
                    )
                    if self.runtime.authorizer is not None:
                        self.runtime.authorizer.authorize(actor, "claim", snapshot=snapshot)
                except RuntimePermissionDeniedError:
                    continue
                if not self._scheduled_planning_available(snapshot):
                    continue
                request = snapshot.specification.autonomous_execution
                if request is None:
                    continue
                acquired = self._acquire_planning_lease(
                    actor,
                    worker_id,
                    min(
                        self.settings.autonomous_worker_lease_seconds,
                        request.maximum_execution_seconds,
                    ),
                    snapshot.specification.task_id,
                )
                if acquired is not None:
                    _, lease = acquired
                    return snapshot, None, lease
        return None

    def _recover_preparation_transition(
        self,
        candidate: AgentRunSnapshot,
        worker_id: str,
        actor: RuntimeActorContext,
    ) -> tuple[AgentRunSnapshot, None, Any] | None:
        snapshot = self.runtime.read_run_authorized(
            candidate.specification.run_id,
            actor,
        )
        task_status = self.task_leases.task_status(snapshot.specification.task_id)
        if task_status == "cancelled":
            self._cancel_runtime(
                snapshot,
                actor,
                reason_code="task_cancelled",
                detail="Authoritative task cancellation observed",
            )
            return None
        if task_status == "failed":
            self._fail_runtime_for_task(snapshot, actor)
            return None
        if task_status == "completed":
            self._cancel_runtime(
                snapshot,
                actor,
                reason_code="task_completed_elsewhere",
                detail="Authoritative task completion superseded autonomous execution",
            )
            return None
        if self.runtime.authorizer is not None:
            self.runtime.authorizer.authorize(
                actor,
                "start_attempt",
                snapshot=snapshot,
            )
        if not self._scheduled_planning_available(snapshot):
            return None
        request = snapshot.specification.autonomous_execution
        if request is None:
            return None
        acquired = self._acquire_planning_lease(
            actor,
            worker_id,
            min(
                self.settings.autonomous_worker_lease_seconds,
                request.maximum_execution_seconds,
            ),
            snapshot.specification.task_id,
        )
        if acquired is None:
            return None
        _, lease = acquired
        return snapshot, None, lease

    def read_result_authorized(
        self, execution_id: str, actor: RuntimeActorContext
    ) -> ModelExecutionResult:
        result = self.executions.get(execution_id)
        if result is None:
            raise AutonomousWorkerError("MODEL_RESULT_PERSISTENCE_FAILED", status_code=404)
        self.runtime.read_run_authorized(result.runtimeRunId, actor)
        return result

    def list_task_results_authorized(
        self, task_id: str, actor: RuntimeActorContext
    ) -> list[ModelExecutionResult]:
        results = self.executions.list_for_task(task_id)
        authorized: list[ModelExecutionResult] = []
        for result in results:
            self.runtime.read_run_authorized(result.runtimeRunId, actor)
            authorized.append(result)
        return authorized

    def _claim_prepare_and_start(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        worker_id: str,
        attempt_id: str,
        *,
        execution: ModelExecutionResult | None,
        assembly: ContextAssembly,
        task_attempt_number: int,
        lease_token: str,
        execution_request_hash: str,
        cycle: int = 0,
    ) -> tuple[AgentRunSnapshot, ModelExecutionResult]:
        """Durably prepare an attempt before it may become ``RUNNING``.

        The model-execution row is the recovery marker for the deterministic runtime
        attempt.  It is deliberately committed while the runtime remains ``STARTING``;
        therefore a committed ``RUNNING`` transition can never be the first durable
        evidence that this worker owns an autonomous request.
        """
        if execution is not None and (
            execution.runtimeAttemptId != attempt_id
            or execution.contextAssemblyId != assembly.id
            or execution.executionRequestHash != execution_request_hash
        ):
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_MISMATCH")

        execution_fence = RuntimeExecutionFence(
            task_id=snapshot.specification.task_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )
        resume_checkpoint_id: str | None = None
        if snapshot.state == AgentRunState.BLOCKED:
            # Bounded review revisions reuse the repository's sanctioned recovery
            # lane: the prior attempt is failed and blocked for recovery, so the
            # next attempt must be planned, unblocked, and resumed from the exact
            # checkpoint the plan selects.
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            snapshot, resume_checkpoint_id = self._plan_revision_recovery(
                snapshot,
                actor,
                cycle,
                execution_fence,
            )
        if snapshot.state == AgentRunState.QUEUED:
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            snapshot = self._handle(
                ClaimAgentRunCommand,
                snapshot,
                actor,
                self._scoped("claim", cycle),
                execution_fence=execution_fence,
                executor_reference=worker_id,
                detail="Autonomous planning execution claimed",
            )
        if snapshot.state == AgentRunState.CLAIMED:
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            if cycle > 0 and resume_checkpoint_id is None:
                # A crash after unblock loses only the in-memory plan. Re-derive
                # its checkpoint from authorized durable history, as begin_attempt
                # itself does, rather than inventing a fresh resume position.
                plan = derive_recovery_plan(
                    snapshot,
                    list(self.runtime.attempts_authorized(snapshot.specification.run_id, actor)),
                    list(self.runtime.checkpoints_authorized(snapshot.specification.run_id, actor)),
                )
                selected = plan.selected_checkpoint
                resume_checkpoint_id = None if selected is None else selected.checkpoint_id
            snapshot = self._handle(
                BeginAttemptCommand,
                snapshot,
                actor,
                self._scoped("begin", cycle),
                execution_fence=execution_fence,
                attempt_id=attempt_id,
                executor_reference=worker_id,
                resume_from_checkpoint_id=resume_checkpoint_id,
                detail="Autonomous planning execution start requested",
            )
        if snapshot.state == AgentRunState.STARTING:
            # Reauthorize and fence the preparation write itself.  ``prepare``
            # repeats the exact lease/emergency check in its transaction.
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            if execution is None:
                execution = self.executions.prepare(
                    snapshot=snapshot,
                    attempt_id=attempt_id,
                    assembly=assembly,
                    worker_id=worker_id,
                    task_attempt_number=task_attempt_number,
                    lease_token=lease_token,
                    execution_request_hash=execution_request_hash,
                    scheduled_actor=actor,
                )
                if (
                    execution.runtimeAttemptId != attempt_id
                    or execution.contextAssemblyId != assembly.id
                    or execution.executionRequestHash != execution_request_hash
                ):
                    raise AutonomousWorkerError("CONTEXT_ASSEMBLY_MISMATCH")
            # A stop, cancellation, lease loss, target change, or permission
            # revocation after preparation must not advance the runtime to running.
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            snapshot = self._handle(
                StartAttemptCommand,
                snapshot,
                actor,
                self._scoped("start", cycle),
                require_execution_enabled=True,
                execution_fence=execution_fence,
                attempt_id=attempt_id,
                detail="Autonomous planning execution started",
            )
        if snapshot.state != AgentRunState.RUNNING or execution is None:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        # Prepared-execution recovery also rechecks live authorization, lifecycle,
        # emergency stop, and the exact fresh lease before checkpoint or provider use.
        self._assert_live_policy(snapshot, actor, worker_id, lease_token)
        return snapshot, execution

    def _plan_revision_recovery(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        cycle: int,
        execution_fence: RuntimeExecutionFence,
    ) -> tuple[AgentRunSnapshot, str | None]:
        """Plan and unblock exactly one bounded revision attempt.

        The recovery plan is repository-derived; the worker never selects its own
        resume position and never bypasses the attempt budget the plan enforces.
        """

        blocking_reason = snapshot.blocking_reason
        if (
            blocking_reason is None
            or blocking_reason.code != "recovery_required"
            or snapshot.recovery_status not in {RecoveryStatus.REQUIRED, RecoveryStatus.PLANNED}
        ):
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        if self.runtime.authorizer is not None:
            self.runtime.authorizer.authorize(actor, "request_recovery_plan", snapshot=snapshot)
            self.runtime.authorizer.authorize(actor, "unblock", snapshot=snapshot)
        planned = self._handle_command(
            RequestRecoveryPlanCommand,
            snapshot,
            actor,
            self._scoped("revision-recovery-plan", cycle),
            execution_fence=execution_fence,
            detail="Bounded plan revision requires a recovery plan",
        )
        plan = planned.recovery_plan
        if plan is None or not plan.recovery_allowed:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        assert planned.snapshot is not None
        snapshot = self._handle(
            UnblockAgentRunCommand,
            planned.snapshot,
            actor,
            self._scoped("revision-unblock", cycle),
            execution_fence=execution_fence,
            detail="Resuming for one bounded plan revision",
        )
        selected = plan.selected_checkpoint
        return snapshot, None if selected is None else selected.checkpoint_id

    async def _call_and_validate(
        self,
        *,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        worker_id: str,
        lease_token: str,
        execution: ModelExecutionResult,
        messages: list[ModelMessage],
    ) -> tuple[
        PlanningReviewResult,
        ModelExecutionResponse,
        int | None,
        int | None,
        int,
        float,
        float | None,
    ]:
        request = snapshot.specification.autonomous_execution
        assert request is not None
        responses: list[ModelExecutionResponse] = []
        provider_requests = 0
        initial = ModelExecutionRequest(
            messages=messages,
            model=request.model_name,
            temperature=0,
            max_output_tokens=request.maximum_output_tokens,
            timeout_seconds=min(
                request.maximum_execution_seconds,
                self.settings.autonomous_worker_max_execution_seconds,
            ),
            task_id=snapshot.specification.task_id,
            correlation_id=snapshot.specification.correlation_id or snapshot.specification.run_id,
            required_capability=ModelCapability.CHAT,
            **self._output_options(request.response_format),
        )
        response = await self._provider_call(
            snapshot,
            actor,
            worker_id,
            lease_token,
            execution.executionId,
            initial,
            provider_requests + 1,
        )
        provider_requests = self.executions.get(execution.executionId).requestCount
        responses.append(response)
        parsed, errors = self._parse_result(response.content, request.response_format)
        if parsed is None:
            self.executions.record_validation_failed(
                execution.executionId,
                worker_id=worker_id,
                lease_token=lease_token,
                request_count=provider_requests,
            )
            if (
                request.maximum_repair_calls == 0
                or self.settings.autonomous_worker_max_repair_calls == 0
                or provider_requests >= request.maximum_provider_requests
                or len(response.content) > 40_000
            ):
                raise AutonomousWorkerError("MODEL_OUTPUT_REPAIR_EXHAUSTED")
            repair = ModelExecutionRequest(
                messages=[
                    ModelMessage(
                        role=MessageRole.SYSTEM,
                        content=self._result_type(
                            request.response_format
                        ).model_json_schema_instruction(),
                    ),
                    ModelMessage(
                        role=MessageRole.USER,
                        content=(
                            "Invalid generated output:\n"
                            f"{response.content}\n"
                            "Validation errors:\n" + "\n".join(errors[:12])
                        ),
                    ),
                ],
                model=request.model_name,
                temperature=0,
                max_output_tokens=request.maximum_output_tokens,
                timeout_seconds=min(
                    request.maximum_execution_seconds,
                    self.settings.autonomous_worker_max_execution_seconds,
                ),
                task_id=snapshot.specification.task_id,
                correlation_id=snapshot.specification.correlation_id
                or snapshot.specification.run_id,
                required_capability=ModelCapability.CHAT,
                **self._output_options(request.response_format),
            )
            response = await self._provider_call(
                snapshot,
                actor,
                worker_id,
                lease_token,
                execution.executionId,
                repair,
                provider_requests + 1,
            )
            provider_requests = self.executions.get(execution.executionId).requestCount
            responses.append(response)
            parsed, _ = self._parse_result(response.content, request.response_format)
            if parsed is None:
                raise AutonomousWorkerError("MODEL_OUTPUT_REPAIR_EXHAUSTED")
        return (
            parsed,
            response,
            self._sum_optional(item.input_tokens for item in responses),
            self._sum_optional(item.output_tokens for item in responses),
            provider_requests,
            sum(item.latency_ms for item in responses),
            self._sum_optional_float(item.estimated_cost_usd for item in responses),
        )

    async def _provider_call(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        worker_id: str,
        lease_token: str,
        execution_id: str,
        request_payload: ModelExecutionRequest,
        request_count: int,
    ) -> ModelExecutionResponse:
        request = snapshot.specification.autonomous_execution
        assert request is not None
        self._assert_live_policy(snapshot, actor, worker_id, lease_token)
        execution = self.executions.get(execution_id)
        assembly = self.executions.load_context_assembly(request.context_assembly_id)
        self._authorize_frozen_context(actor, assembly)
        scheduled = is_scheduled_planning(snapshot.specification.run_id)
        policy = getattr(self.settings, "improvement_schedule_policy", None)
        remote_scheduled = scheduled and policy is not None and remote_planner_selected(policy)
        if scheduled and assembly.executionBudget is None:
            raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED")
        if remote_scheduled:
            try:
                require_remote_planning_context(assembly, self.settings.improvement_schedule_policy)
            except DomainError:
                raise AutonomousWorkerError("SCHEDULED_PLANNER_NOT_QUALIFIED") from None
        allowed_direct = None
        if assembly.executionBudget is not None:
            providers = direct_providers(self.router)
            if scheduled:
                # Limit both budget estimation and eligibility probes to the pinned adapter.
                if remote_scheduled:
                    providers = tuple(
                        provider
                        for provider in providers
                        if provider.name == request.provider_preference and not provider.is_local
                    )
                else:
                    providers = tuple(
                        provider
                        for provider in providers
                        if provider.name == request.provider_preference
                        and type(provider) is OllamaProvider
                        and provider.is_local
                    )
            allowed_direct = frozenset(provider.name for provider in providers)
            if not allowed_direct or (
                request.provider_preference and request.provider_preference not in allowed_direct
            ):
                raise AutonomousWorkerError("BOUNDED_PROVIDER_REQUIRED", status_code=503)
            try:
                stage = validate_runtime_budget(snapshot, assembly.executionBudget)
                models = [
                    self.router.effective_model(
                        provider,
                        request_payload,
                        RoutingRequirements(
                            preferred_model=request.model_name,
                            required_capability=ModelCapability.CHAT,
                        ),
                    )
                    for provider in providers
                ]
                bound = max(
                    direct_request_bound(request_payload, model) for model in (models or [None])
                )
                if (
                    bound > assembly.executionBudget.maximumTokens
                    or bound - (request_payload.max_output_tokens or 0) > stage.maximumInputTokens
                ):
                    raise ValueError("Request exceeds conservative stage reservation")
            except ValueError:
                raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED") from None
        free_mode = self.settings.model_execution_mode == "free_only"
        allow_hosted = (
            remote_scheduled or not scheduled
        ) and self.settings.verified_cloud_execution_allowed
        if not free_mode and request.correction_policy is not None:
            if execution.requestCount >= request_count:
                raise AutonomousWorkerError("MODEL_DISPATCH_OUTCOME_UNKNOWN")
            self.reserve_planning_dispatch(
                snapshot, execution, actor, worker_id, lease_token, "worker", request_count
            )
        if not free_mode and not scheduled:
            self.executions.record_call_started(
                execution_id,
                worker_id=worker_id,
                lease_token=lease_token,
                request_count=request_count,
            )

        physical_count = request_count - 1
        previous_provider = None

        async def before_dispatch(provider_name: str, model: str) -> None:
            nonlocal physical_count, previous_provider
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            self.assert_provider_activation(provider_name)
            current = self.executions.get(execution_id)
            if current.requestCount != physical_count:
                raise AutonomousWorkerError("MODEL_DISPATCH_OUTCOME_UNKNOWN")
            if physical_count >= request.maximum_provider_requests:
                raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED")
            physical_count += 1
            dispatch_kind = (
                "fallback"
                if previous_provider and previous_provider != provider_name
                else "retry"
                if previous_provider
                else "repair"
                if request_count > 1
                else "initial"
            )
            previous_provider = provider_name
            if request.correction_policy is not None:
                self.reserve_planning_dispatch(
                    snapshot, current, actor, worker_id, lease_token, "worker", physical_count
                )
            self.executions.record_call_started(
                execution_id,
                worker_id=worker_id,
                lease_token=lease_token,
                request_count=physical_count,
                provider=provider_name,
                model=model,
                dispatch_kind=dispatch_kind,
            )

        async def budget_dispatch(provider_name: str, model: str) -> None:
            nonlocal physical_count
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            self.assert_provider_activation(provider_name)
            if assembly.executionBudget is not None:
                if provider_name not in {
                    provider.name for provider in direct_providers(self.router)
                }:
                    raise AutonomousWorkerError("BOUNDED_PROVIDER_REQUIRED", status_code=503)
                stage = validate_runtime_budget(snapshot, assembly.executionBudget)
                bound = direct_request_bound(request_payload, model)
                if (
                    bound > assembly.executionBudget.maximumTokens
                    or bound - (request_payload.max_output_tokens or 0) > stage.maximumInputTokens
                ):
                    raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED")
            if scheduled:
                try:
                    await verify_planner_dispatch(
                        self.settings,
                        self.router,
                        provider_name,
                        model,
                        request.planner_profile_sha256,
                        app=getattr(self.development_executor, "app", None),
                    )
                    if remote_scheduled:
                        require_remote_planning_context(
                            assembly, self.settings.improvement_schedule_policy
                        )
                except DomainError as exc:
                    raise AutonomousWorkerError("SCHEDULED_PLANNER_NOT_QUALIFIED") from exc
                # Metadata I/O can outlive the lease or an operator decision.
                self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            if free_mode:
                await before_dispatch(provider_name, model)
            else:
                if physical_count >= request.maximum_provider_requests:
                    raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED")
                physical_count += 1
                if scheduled:
                    self.executions.record_call_started(
                        execution_id,
                        worker_id=worker_id,
                        lease_token=lease_token,
                        request_count=physical_count,
                        provider=provider_name,
                        model=model,
                        dispatch_kind="initial",
                        scheduled_actor=actor,
                    )
                    # A later revocation cannot undo a committed call intent,
                    # but can still prevent the provider request.
                    self._assert_live_policy(snapshot, actor, worker_id, lease_token)

        async def after_failure(provider_name: str, model: str, category: str) -> None:
            self._assert_live_policy(snapshot, actor, worker_id, lease_token)
            self.executions.record_provider_failure(
                execution_id,
                worker_id=worker_id,
                lease_token=lease_token,
                provider=provider_name,
                model=model,
                category=category,
            )

        requirements = RoutingRequirements(
            provider_allowlist=allowed_direct,
            requested_provider=request.provider_preference,
            required_capability=ModelCapability.CHAT,
            preferred_model=request.model_name,
            prefer_local=self.settings.model_prefer_local and not remote_scheduled,
            allow_remote=allow_hosted,
            allow_fallback=allow_hosted and not scheduled,
            allow_quota_fallback=allow_hosted and not scheduled,
            maximum_fallbacks=(
                min(20, max(0, len(self.router.registry.list()) - 1))
                if allow_hosted and not scheduled
                else 0
            ),
        )
        budget = TaskBudget(
            maximum_requests=(
                max(1, request.maximum_provider_requests - physical_count) if free_mode else 1
            ),
            maximum_output_tokens=request.maximum_output_tokens,
            maximum_input_tokens=assembly.executionBudget.direct_stage().maximumInputTokens
            if assembly.executionBudget is not None
            else None,
            maximum_total_tokens=assembly.executionBudget.maximumTokens
            if assembly.executionBudget is not None
            else None,
        )
        timeout = self.execution_timeout(snapshot)
        request_payload = request_payload.model_copy(update={"timeout_seconds": timeout})
        dispatch_options = {}
        if free_mode or assembly.executionBudget is not None:
            dispatch_options = {
                "before_dispatch": budget_dispatch
                if assembly.executionBudget is not None
                else before_dispatch,
                "after_failure": after_failure,
            }
        elif assembly.reviewedArtifactReferences or assembly.researchReferences:
            # Permission can change during provider eligibility or capacity waits.
            dispatch_options["before_dispatch"] = budget_dispatch

        def renewal_guard(session):
            self.executions.guard_renewal(session, execution_id, actor, worker_id, lease_token)

        heartbeat = asyncio.create_task(
            self._lease_heartbeat(
                snapshot.specification.task_id,
                worker_id,
                lease_token,
                commit_guard=renewal_guard if scheduled else None,
            )
        )
        try:
            async with asyncio.timeout(timeout):
                response = await self.router.execute(
                    request=request_payload,
                    requirements=requirements,
                    budget=budget,
                    **dispatch_options,
                )
        except TimeoutError as exc:
            raise AutonomousWorkerError("MODEL_EXECUTION_TIMEOUT") from exc
        except RequestTimeoutError as exc:
            raise AutonomousWorkerError("MODEL_EXECUTION_TIMEOUT") from exc
        except QuotaExhaustedError as exc:
            raise AutonomousWorkerError("FREE_CAPACITY_UNAVAILABLE", status_code=503) from exc
        except BudgetExceededError as exc:
            raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED") from exc
        except ProviderExecutionDisabledError as exc:
            raise AutonomousWorkerError("MODEL_EXECUTION_DISABLED", status_code=503) from exc
        except UnknownProviderError as exc:
            raise AutonomousWorkerError(
                "FREE_CAPACITY_UNAVAILABLE" if free_mode else "NO_LOCAL_PROVIDER_AVAILABLE",
                status_code=503,
            ) from exc
        except MalformedProviderResponseError as exc:
            raise AutonomousWorkerError("MODEL_OUTPUT_INVALID") from exc
        except ModelProviderError as exc:
            raise AutonomousWorkerError(
                "FREE_CAPACITY_UNAVAILABLE" if free_mode else "NO_LOCAL_PROVIDER_AVAILABLE",
                status_code=503,
            ) from exc
        finally:
            heartbeat.cancel()
            try:
                await heartbeat
            except asyncio.CancelledError:
                pass
        self._assert_live_policy(snapshot, actor, worker_id, lease_token)
        if free_mode:
            request_count = physical_count
        self.executions.record_response_received(
            execution_id,
            worker_id=worker_id,
            lease_token=lease_token,
            request_count=request_count,
        )
        return response

    async def _lease_heartbeat(
        self, task_id: str, worker_id: str, lease_token: str, *, commit_guard=None
    ) -> None:
        while True:
            await asyncio.sleep(self.settings.autonomous_worker_heartbeat_interval_seconds)
            self.task_leases.renew_lease(
                task_id,
                worker_id,
                lease_token,
                self.settings.autonomous_worker_lease_seconds,
                **({"commit_guard": commit_guard} if commit_guard is not None else {}),
            )

    def _acquire_planning_lease(self, actor, worker_id, seconds, task_id):
        from app.agent_runtime.authorization import ScheduledPlanningActor

        if isinstance(actor, ScheduledPlanningActor) and task_id.startswith("task-improve-"):
            try:
                return self.task_leases.acquire_task(
                    worker_id,
                    seconds,
                    task_id,
                    scheduled_actor=actor,
                )
            except RuntimePermissionDeniedError:
                return None
        return self.task_leases.acquire_task(worker_id, seconds, task_id)

    def _require_scheduled_planning(self, snapshot):
        if is_scheduled_planning(snapshot.specification.run_id):
            with self.executions.sessions() as session:
                require_scheduled_planning(
                    session, self.settings, self.runtime.authorizer.identity, snapshot.specification
                )

    def _scheduled_planning_available(self, snapshot):
        try:
            self._require_scheduled_planning(snapshot)
        except DomainError as exc:
            if exc.code != "SCHEDULED_PLANNING_UNAVAILABLE":
                raise
            return False
        return True

    def _assert_live_policy(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        worker_id: str,
        lease_token: str,
    ) -> None:
        self.validate_enabled()
        current = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
        self._require_scheduled_planning(current)
        if not self.executions.target_identity_active(current.specification.agent_id):
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        if current.state in {
            AgentRunState.CANCEL_REQUESTED,
            AgentRunState.CANCELLING,
            AgentRunState.CANCELLED,
        }:
            raise AutonomousWorkerError("EXECUTION_CANCELLED")
        request = current.specification.autonomous_execution
        if request is not None:
            self._authorize_frozen_context(
                actor, self.executions.load_context_assembly(request.context_assembly_id)
            )
        if (
            request is not None
            and request.correction_policy is not None
            and (
                current.specification.deadline is None
                or current.specification.deadline <= datetime.now(UTC)
            )
        ):
            raise AutonomousWorkerError("MODEL_EXECUTION_TIMEOUT")
        if self.runtime.authorizer is not None:
            self.runtime.authorizer.authorize(actor, "start_attempt", snapshot=current)
        self.task_leases.assert_current(
            snapshot.specification.task_id,
            worker_id,
            lease_token,
        )

    @staticmethod
    def _execution_checkpoint_digest(execution: ModelExecutionResult, name: str) -> str:
        return (
            "sha256:"
            + sha256(
                canonical_json(
                    {
                        "executionId": execution.executionId,
                        "name": name,
                        "requestHash": execution.requestHash,
                        "resultHash": execution.resultHash,
                    }
                ).encode()
            ).hexdigest()
        )

    def _checkpoint(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        attempt_id: str,
        name: str,
    ) -> AgentRunSnapshot:
        digest = self._execution_checkpoint_digest(execution, name)
        return self._handle(
            RecordCheckpointCommand,
            snapshot,
            actor,
            f"checkpoint-{name}",
            require_execution_enabled=True,
            execution_fence=self._checkpoint_execution_fence.get(),
            checkpoint_id=f"checkpoint-{execution.executionId[-32:]}-{name}",
            attempt_id=attempt_id,
            state_reference=f"model-execution:{execution.executionId}:{name}",
            integrity_digest=digest,
            checkpoint_metadata={
                "executionId": execution.executionId,
                "stage": name,
            },
        )

    def _checkpoint_with_fence(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        attempt_id: str,
        name: str,
        worker_id: str,
        lease_token: str,
    ) -> AgentRunSnapshot:
        fence = RuntimeExecutionFence(
            task_id=snapshot.specification.task_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )
        token = self._checkpoint_execution_fence.set(fence)
        try:
            return self._checkpoint(snapshot, actor, execution, attempt_id, name)
        finally:
            self._checkpoint_execution_fence.reset(token)

    @staticmethod
    def _review_checkpoint_id(execution: ModelExecutionResult, name: str) -> str:
        return f"checkpoint-{execution.executionId[-32:]}-{name}"

    @staticmethod
    def _review_digest(
        execution: ModelExecutionResult,
        name: str,
        decision: PlanReviewDecision,
    ) -> str:
        return (
            "sha256:"
            + sha256(
                canonical_json(
                    {
                        "executionId": execution.executionId,
                        "name": name,
                        "requestHash": execution.requestHash,
                        "resultHash": execution.resultHash,
                        "outcome": decision.outcome.value,
                        "reasonCode": decision.reason_code,
                        "findings": list(decision.findings),
                        "policyVersion": PLAN_REVIEW_POLICY_VERSION,
                        **(
                            {"verificationDigest": decision.verification_digest}
                            if decision.verification_digest is not None
                            else {}
                        ),
                        **(
                            {"correctionPolicyDigest": decision.correction_policy_digest}
                            if decision.correction_policy_digest is not None
                            else {}
                        ),
                    }
                ).encode()
            ).hexdigest()
        )

    def _durable_review_decision(
        self,
        execution: ModelExecutionResult,
        actor: RuntimeActorContext,
    ) -> PlanReviewDecision | None:
        """Return the repository-authoritative review decision for one exact attempt.

        The record is bound to the exact runtime attempt that produced the plan,
        never to the latest attempt, and a record that fails its integrity check
        fails closed instead of being silently re-derived.
        """

        name = self._scoped("review", self._attempt_cycle(execution.runtimeAttemptId))
        checkpoint_id = self._review_checkpoint_id(execution, name)
        for checkpoint in self.runtime.checkpoints_authorized(execution.runtimeRunId, actor):
            if checkpoint.checkpoint_id != checkpoint_id:
                continue
            if (
                checkpoint.attempt_id != execution.runtimeAttemptId
                or checkpoint.state_reference != f"model-execution:{execution.executionId}:{name}"
            ):
                raise AutonomousWorkerError("PLAN_REVIEW_RECORD_CORRUPT")
            try:
                decision = decision_from_metadata(checkpoint.metadata)
            except PlanReviewRecordError as exc:
                raise AutonomousWorkerError("PLAN_REVIEW_RECORD_CORRUPT") from exc
            if checkpoint.integrity_digest != self._review_digest(execution, name, decision):
                raise AutonomousWorkerError("PLAN_REVIEW_RECORD_CORRUPT")
            if decision.correction_policy_digest is not None:
                current = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
                request = current.specification.autonomous_execution
                policy = None if request is None else request.correction_policy
                if (
                    policy is None
                    or self._correction_policy_digest(policy) != decision.correction_policy_digest
                ):
                    raise AutonomousWorkerError("PLAN_REVIEW_RECORD_CORRUPT")
            if decision.verification_digest is not None:
                verdict = self.verifier.read(execution, actor)
                if verdict is None or verdict.digest != decision.verification_digest:
                    raise AutonomousWorkerError("PLAN_REVIEW_RECORD_CORRUPT")
            return decision
        return None

    def _resolve_review(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        worker_id: str,
        lease_token: str,
    ) -> tuple[AgentRunSnapshot, PlanReviewDecision]:
        """Evaluate the persisted plan once and durably record the outcome.

        A committed review record is authoritative: replay and recovery reuse it
        instead of producing a second review for the same attempt.
        """

        existing = self._durable_review_decision(execution, actor)
        if existing is not None:
            return snapshot, existing
        if execution.result is None:
            raise AutonomousWorkerError("MODEL_RESULT_CORRUPT")
        decision = evaluate_plan(execution.result)
        request = snapshot.specification.autonomous_execution
        if request is not None and request.verification_criteria:
            verdict = self.verifier.read(execution, actor)
            if verdict is None:
                raise AutonomousWorkerError("VERIFICATION_REQUIRED")
            if verdict.outcome != "passed":
                policy = request.correction_policy
                can_correct = (
                    policy is not None
                    and verdict.outcome in {"failed", "needs_correction"}
                    and decision.outcome != PlanReviewOutcome.ESCALATED
                    and self._attempt_cycle(execution.runtimeAttemptId) < policy.maximum_corrections
                )
                decision = PlanReviewDecision(
                    outcome=PlanReviewOutcome.REVISION_REQUESTED
                    if can_correct
                    else PlanReviewOutcome.ESCALATED,
                    reason_code="independent_verification_" + verdict.outcome,
                    findings=tuple(
                        "criterion:" + check.criterionId + ":" + check.outcome
                        for check in verdict.checks
                        if check.outcome != "passed"
                    )
                    if policy is not None
                    else ("independent_verification_" + verdict.outcome,),
                    verification_digest=verdict.digest if policy is not None else None,
                    correction_policy_digest=self._correction_policy_digest(policy)
                    if policy is not None
                    else None,
                )
        if (
            request is not None
            and request.correction_policy is not None
            and decision.outcome == PlanReviewOutcome.REVISION_REQUESTED
            and decision.correction_policy_digest is None
        ):
            verdict = self.verifier.read(execution, actor)
            if verdict is None:
                raise AutonomousWorkerError("VERIFICATION_REQUIRED")
            decision = PlanReviewDecision(
                outcome=decision.outcome,
                reason_code=decision.reason_code,
                findings=decision.findings,
                verification_digest=verdict.digest,
                correction_policy_digest=self._correction_policy_digest(request.correction_policy),
            )
        if (
            request is not None
            and request.correction_policy is not None
            and decision.outcome == PlanReviewOutcome.REVISION_REQUESTED
            and self._attempt_cycle(execution.runtimeAttemptId)
            >= request.correction_policy.maximum_corrections
        ):
            decision = PlanReviewDecision(
                outcome=PlanReviewOutcome.ESCALATED,
                reason_code="planning_correction_limit_reached",
                findings=decision.findings,
                verification_digest=decision.verification_digest,
                correction_policy_digest=self._correction_policy_digest(request.correction_policy),
            )
        # Stop, cancellation, lease loss, target lifecycle, and authorization are
        # rechecked immediately before the durable review commit; the fence check
        # locks the target row and the checkpoint command repeats the stop and
        # lease checks inside its own transaction.
        self._assert_live_policy(snapshot, actor, worker_id, lease_token)
        self.executions.assert_advance_allowed(
            execution.executionId,
            worker_id=worker_id,
            lease_token=lease_token,
        )
        snapshot = self._record_review_checkpoint(
            self.runtime.read_run_authorized(snapshot.specification.run_id, actor),
            actor,
            execution,
            decision,
            worker_id,
            lease_token,
        )
        return snapshot, decision

    @staticmethod
    def _correction_policy_digest(policy):
        return sha256(canonical_json(policy.model_dump(mode="json")).encode()).hexdigest()

    def reserve_planning_dispatch(
        self, snapshot, execution, actor, worker_id, lease_token, role, request_index
    ):
        """Reserve a physical call using the native run version and checkpoint ledger."""
        from app.models.agent_runtime import stable_hash

        policy = snapshot.specification.autonomous_execution.correction_policy
        if policy is None:
            return
        current = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
        slot = stable_hash([execution.executionId, role, request_index])[:40]
        checkpoint_id = "checkpoint-dispatch-" + slot
        records = self.runtime.checkpoints_authorized(execution.runtimeRunId, actor)
        reservations = [
            item for item in records if item.metadata.get("schemaName") == "planning-dispatch-1"
        ]
        policy_digest = self._correction_policy_digest(policy)
        for item in reservations:
            if (
                item.integrity_digest != "sha256:" + stable_hash(item.metadata)
                or item.metadata.get("policyDigest") != policy_digest
            ):
                raise AutonomousWorkerError("MODEL_RESULT_CORRUPT")
            if item.checkpoint_id == checkpoint_id:
                if role == "critic" and item.metadata.get("ownerDigest") == stable_hash(
                    [worker_id, lease_token]
                ):
                    raise AutonomousWorkerError("VERIFICATION_IN_PROGRESS")
                raise AutonomousWorkerError("MODEL_DISPATCH_OUTCOME_UNKNOWN")
        if sorted(item.metadata.get("ordinal", 0) for item in reservations) != list(
            range(1, len(reservations) + 1)
        ):
            raise AutonomousWorkerError("MODEL_RESULT_CORRUPT")
        if len(reservations) >= policy.maximum_model_dispatches:
            raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED")
        metadata = {
            "schemaName": "planning-dispatch-1",
            "executionId": execution.executionId,
            "role": role,
            "requestIndex": request_index,
            "policyDigest": policy_digest,
            "ownerDigest": stable_hash([worker_id, lease_token]),
            "ordinal": len(reservations) + 1,
        }
        result = self._handle_command(
            RecordCheckpointCommand,
            current,
            actor,
            "dispatch-" + slot,
            require_execution_enabled=True,
            execution_fence=RuntimeExecutionFence(
                task_id=execution.taskId, worker_id=worker_id, lease_token=lease_token
            ),
            checkpoint_id=checkpoint_id,
            attempt_id=execution.runtimeAttemptId,
            state_reference=f"planning-dispatch:{execution.executionId}:{role}:{request_index}",
            integrity_digest="sha256:" + stable_hash(metadata),
            checkpoint_metadata=metadata,
        )
        if result.idempotent_replay:
            raise AutonomousWorkerError("MODEL_DISPATCH_OUTCOME_UNKNOWN")

    def execution_timeout(self, snapshot):
        request = snapshot.specification.autonomous_execution
        assert request is not None
        timeout = min(
            request.maximum_execution_seconds, self.settings.autonomous_worker_max_execution_seconds
        )
        if request.correction_policy is not None:
            deadline = snapshot.specification.deadline
            if deadline is None:
                raise AutonomousWorkerError("MODEL_EXECUTION_TIMEOUT")
            timeout = min(timeout, (deadline - datetime.now(UTC)).total_seconds())
            if timeout <= 0:
                raise AutonomousWorkerError("MODEL_EXECUTION_TIMEOUT")
        return timeout

    def _record_review_checkpoint(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        decision: PlanReviewDecision,
        worker_id: str,
        lease_token: str,
    ) -> AgentRunSnapshot:
        name = self._scoped("review", self._attempt_cycle(execution.runtimeAttemptId))
        fence = RuntimeExecutionFence(
            task_id=snapshot.specification.task_id,
            worker_id=worker_id,
            lease_token=lease_token,
        )
        return self._handle(
            RecordCheckpointCommand,
            snapshot,
            actor,
            f"checkpoint-{name}",
            require_execution_enabled=True,
            execution_fence=fence,
            checkpoint_id=self._review_checkpoint_id(execution, name),
            attempt_id=execution.runtimeAttemptId,
            state_reference=f"model-execution:{execution.executionId}:{name}",
            integrity_digest=self._review_digest(execution, name, decision),
            checkpoint_metadata={
                "executionId": execution.executionId,
                "stage": name,
                **decision.as_metadata(),
            },
        )

    def _advance_revision(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        decision: PlanReviewDecision,
        *,
        worker_id: str,
        lease_token: str | None,
    ) -> ModelExecutionResult | None:
        """Advance one reviewed attempt into a bounded retry or a terminal failure.

        Every step is derived from durable repository state, so an interrupted
        revision resumes at the exact step that has not committed yet.
        """

        cycle = self._attempt_cycle(execution.runtimeAttemptId)
        current = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
        specification = current.specification
        task_status = self.task_leases.task_status(execution.taskId)
        if task_status not in {"retrying", "failed"}:
            # The runtime attempt budget and the task retry budget both bound the
            # revision loop; exhaustion of either terminates it deterministically.
            exhausted = current.attempt_count >= specification.maximum_permitted_attempts
            if lease_token is None:
                acquired = self._acquire_planning_lease(
                    actor,
                    worker_id,
                    self.settings.autonomous_worker_lease_seconds,
                    execution.taskId,
                )
                if acquired is None:
                    return None
                _, lease = acquired
                lease_token = lease.leaseToken
                current = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
            self._assert_live_policy(current, actor, worker_id, lease_token)
            self.executions.assert_advance_allowed(
                execution.executionId,
                worker_id=worker_id,
                lease_token=lease_token,
            )
            failure_options = {}
            if specification.autonomous_execution.correction_policy is not None:
                action = "fail_run" if exhausted else "fail_attempt"
                self._authorize_recovery_action(current, actor, action)
                failure_options["failure_guard"] = lambda session: self.executions.revision_guard(
                    session,
                    execution.executionId,
                    worker_id,
                    lease_token,
                    lambda live: self._authorize_recovery_action(
                        live, actor, action, session=session
                    ),
                )
            task = self.task_leases.fail_task(
                execution.taskId,
                worker_id,
                lease_token,
                {
                    "code": "PLANNING_REVIEW_REVISION_REQUESTED",
                    "message": "Deterministic plan review requested one bounded revision.",
                    "retryable": not exhausted,
                    "reasonCode": decision.reason_code,
                    "findings": list(decision.findings),
                },
                retryable=not exhausted,
                **failure_options,
            )
            task_status = task.status
        if task_status == "failed":
            self._authorize_recovery_action(current, actor, "fail_run")
            self._fail_runtime_for_task(current, actor)
            return self.executions.mark_failed(
                execution.executionId,
                REVISION_EXHAUSTED_FAILURE_CODE,
            )
        if current.state == AgentRunState.RUNNING:
            self._authorize_recovery_action(current, actor, "fail_attempt")
            current = self._handle(
                FailAttemptCommand,
                current,
                actor,
                self._scoped("review-revision-attempt", cycle),
                require_execution_enabled=True,
                attempt_id=execution.runtimeAttemptId,
                failure_category=FailureClassification.VALIDATION,
                failure_detail="Deterministic plan review requested one bounded revision",
            )
        if current.state != AgentRunState.BLOCKED:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        return self.executions.mark_failed(
            execution.executionId,
            REVISION_REQUESTED_FAILURE_CODE,
        )

    def _revision_findings(
        self,
        run_id: str,
        cycle: int,
        actor: RuntimeActorContext,
    ) -> tuple[str, ...]:
        """Return the durable findings that authorize this exact revision cycle."""

        if cycle == 0:
            return ()
        previous_attempt_id = self._attempt_id(run_id, cycle - 1)
        previous = self.executions.get(self.executions.execution_id(run_id, previous_attempt_id))
        if previous is None or previous.runtimeAttemptId != previous_attempt_id:
            raise AutonomousWorkerError("PLAN_REVIEW_RECORD_CORRUPT")
        decision = self._durable_review_decision(previous, actor)
        if decision is None or decision.outcome is not PlanReviewOutcome.REVISION_REQUESTED:
            raise AutonomousWorkerError("PLAN_REVIEW_RECORD_CORRUPT")
        return decision.findings

    def _assert_verified(self, snapshot, execution, actor):
        request = snapshot.specification.autonomous_execution
        if request is not None and request.verification_criteria:
            verdict = self.verifier.read(execution, actor)
            if verdict is None or verdict.outcome != "passed":
                raise AutonomousWorkerError("VERIFICATION_REQUIRED")

    def _finalize(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        worker_id: str,
        lease_token: str,
    ) -> ModelExecutionResult:
        self._assert_live_policy(snapshot, actor, worker_id, lease_token)
        self._assert_verified(snapshot, execution, actor)
        self._authorize_recovery_action(snapshot, actor, "complete_run")
        execution = self.executions.mark_finalization_pending(
            execution.executionId,
            worker_id=worker_id,
            lease_token=lease_token,
        )
        if self.coordinator is not None and not is_scheduled_planning(execution.runtimeRunId):
            graph = self.coordinator.decomposition.current(
                execution.taskId, actor_id=actor.actor_id
            )
            if graph is not None and graph.status == "ready":
                self.coordinator.prepare(
                    execution.taskId,
                    graph.id,
                    execution.runtimeRunId,
                    actor,
                )
                current = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
                if current.state == AgentRunState.RUNNING:
                    fence = RuntimeExecutionFence(
                        task_id=execution.taskId,
                        worker_id=worker_id,
                        lease_token=lease_token,
                    )
                    self._handle(
                        CompleteAttemptCommand,
                        current,
                        actor,
                        self._scoped(
                            "complete-attempt-for-coordination",
                            self._attempt_cycle(execution.runtimeAttemptId),
                        ),
                        require_execution_enabled=True,
                        execution_fence=fence,
                        attempt_id=execution.runtimeAttemptId,
                        detail="Validated planning result handed to production coordinator",
                    )
                return self.executions.mark_completed(execution.executionId)
        self.task_leases.complete_task(
            execution.taskId,
            worker_id,
            lease_token,
            f"model-execution:{execution.executionId}",
            completion_guard=lambda session: self.executions.completion_guard(
                session,
                execution.executionId,
                worker_id,
                lease_token,
                lambda current: self._authorize_recovery_action(
                    current, actor, "complete_run", session=session
                ),
            ),
        )
        snapshot = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
        return self._finalize_committed_task(snapshot, actor, execution)

    def _finalize_committed_task(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
    ) -> ModelExecutionResult:
        self.task_leases.assert_execution_enabled()
        self._assert_verified(snapshot, execution, actor)
        task_state = self.task_leases.task_recovery_state(execution.taskId)
        if (
            task_state is None
            or task_state[0] != "completed"
            or task_state[1] != f"model-execution:{execution.executionId}"
        ):
            raise AutonomousWorkerError("MODEL_RESULT_CONFLICT")
        if snapshot.state == AgentRunState.RUNNING:
            snapshot = self._handle(
                CompleteAttemptCommand,
                snapshot,
                actor,
                self._scoped(
                    "complete-attempt",
                    self._attempt_cycle(execution.runtimeAttemptId),
                ),
                require_execution_enabled=True,
                attempt_id=execution.runtimeAttemptId,
                detail="Validated planning result persisted",
            )
        if snapshot.state == AgentRunState.CLAIMED:
            snapshot = self._handle(
                CompleteAgentRunCommand,
                snapshot,
                actor,
                "complete-run",
                require_execution_enabled=True,
                detail="Autonomous planning execution completed",
            )
        if snapshot.state != AgentRunState.SUCCEEDED:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        return self.executions.mark_completed(execution.executionId)

    @staticmethod
    def _scheduled_pause_fence(execution, worker_id, lease_token):
        if not is_scheduled_planning(execution.runtimeRunId):
            return None
        return RuntimeExecutionFence(
            task_id=execution.taskId, worker_id=worker_id, lease_token=lease_token
        )

    def _pause_for_review(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        worker_id: str,
        lease_token: str,
    ) -> ModelExecutionResult:
        cycle = self._attempt_cycle(execution.runtimeAttemptId)
        snapshot = self._confirm_review_pause(
            snapshot,
            actor,
            reason_code="model_result_review_required",
            execution_fence=self._scheduled_pause_fence(execution, worker_id, lease_token),
            request_suffix=self._scoped("request-review", cycle),
            request_detail="Validated result requires human review",
            confirm_suffix=self._scoped("confirm-review", cycle),
            confirm_detail="Execution paused for human review",
        )
        self.task_leases.pause_for_review(
            execution.taskId,
            worker_id,
            lease_token,
            f"model-execution:{execution.executionId}",
        )
        return self.executions.mark_failed(
            execution.executionId,
            "human_review_required",
            human_review=True,
        )

    def _safe_pause_after_failure(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
        worker_id: str,
        lease_token: str,
        failure_code: str,
    ) -> ModelExecutionResult:
        current = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
        if (
            current.state in {AgentRunState.PAUSE_REQUESTED, AgentRunState.PAUSED}
            and current.pause_reason is not None
        ):
            failure_code = current.pause_reason.code
        cycle = self._attempt_cycle(execution.runtimeAttemptId)
        current = self._confirm_review_pause(
            current,
            actor,
            reason_code=failure_code,
            execution_fence=self._scheduled_pause_fence(execution, worker_id, lease_token),
            request_suffix=self._scoped("request-failure-review", cycle),
            request_detail="Autonomous execution requires operator review",
            confirm_suffix=self._scoped("confirm-failure-review", cycle),
            confirm_detail="Execution paused for operator review",
        )
        self.task_leases.pause_for_review(
            execution.taskId,
            worker_id,
            lease_token,
            None,
        )
        return self.executions.mark_failed(
            execution.executionId,
            failure_code,
            human_review=True,
        )

    def _reconcile_uncommitted_review(
        self,
        snapshot: AgentRunSnapshot,
        execution: ModelExecutionResult,
    ) -> bool:
        if (
            snapshot.state != AgentRunState.PAUSED
            or snapshot.pause_reason is None
            or self.task_leases.task_status(execution.taskId) != "under_review"
        ):
            return False
        self.executions.mark_failed(
            execution.executionId,
            snapshot.pause_reason.code,
            human_review=True,
        )
        return True

    def _pause_pre_execution(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        worker_id: str,
        lease_token: str,
        failure_code: str,
    ) -> None:
        current = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
        current = self._confirm_review_pause(
            current,
            actor,
            reason_code=failure_code,
            request_suffix="pre-execution-review-request",
            request_detail="Autonomous execution request requires operator review",
            confirm_suffix="pre-execution-review-confirm",
            confirm_detail="Autonomous execution paused before model access",
            requestable_states={
                AgentRunState.QUEUED,
                AgentRunState.CLAIMED,
                AgentRunState.RUNNING,
            },
        )
        self.task_leases.pause_for_review(
            snapshot.specification.task_id,
            worker_id,
            lease_token,
            None,
        )

    def _recover_pre_execution_pause(
        self,
        worker_id: str,
        actor: RuntimeActorContext,
        task_id: str | None = None,
    ) -> bool:
        for page in self.executions.iter_pre_execution_pause_recovery_pages():
            for candidate in page:
                if task_id is not None and candidate.specification.task_id != task_id:
                    continue
                try:
                    if self._recover_pre_execution_pause_candidate(
                        candidate,
                        worker_id,
                        actor,
                    ):
                        return True
                except RuntimePermissionDeniedError:
                    continue
        return False

    def _recover_pre_execution_pause_candidate(
        self,
        candidate: AgentRunSnapshot,
        worker_id: str,
        actor: RuntimeActorContext,
    ) -> bool:
        current = self.runtime.read_run_authorized(
            candidate.specification.run_id,
            actor,
        )
        pause_reason = current.pause_reason
        if pause_reason is None or pause_reason.code not in PRE_EXECUTION_REVIEW_CODES:
            return False
        task_id = current.specification.task_id
        task_status = self.task_leases.task_status(task_id)
        if task_status == "cancelled":
            self._authorize_recovery_action(current, actor, "confirm_cancellation")
            self._cancel_runtime(
                current,
                actor,
                reason_code="task_cancelled",
                detail="Authoritative task cancellation observed",
            )
            return True
        if task_status == "failed":
            self._authorize_recovery_action(current, actor, "fail_run")
            self._fail_runtime_for_task(current, actor)
            return True
        if task_status == "completed":
            self._authorize_recovery_action(current, actor, "confirm_cancellation")
            self._cancel_runtime(
                current,
                actor,
                reason_code="task_completed_elsewhere",
                detail="Authoritative task completion superseded autonomous execution",
            )
            return True
        if current.state == AgentRunState.PAUSED and task_status == "under_review":
            return False
        request = current.specification.autonomous_execution
        if request is None:
            return False
        self._authorize_recovery_action(current, actor, "confirm_pause")
        acquired = self._acquire_planning_lease(
            actor,
            worker_id,
            min(
                self.settings.autonomous_worker_lease_seconds,
                request.maximum_execution_seconds,
            ),
            task_id,
        )
        if acquired is None:
            return False
        _, lease = acquired
        current = self.runtime.read_run_authorized(
            current.specification.run_id,
            actor,
        )
        current = self._confirm_review_pause(
            current,
            actor,
            reason_code=pause_reason.code,
            request_suffix="pre-execution-review-request",
            request_detail="Autonomous execution request requires operator review",
            confirm_suffix="pre-execution-review-confirm",
            confirm_detail="Autonomous execution paused before model access",
            requestable_states={
                AgentRunState.QUEUED,
                AgentRunState.CLAIMED,
                AgentRunState.RUNNING,
            },
        )
        try:
            self.task_leases.pause_for_review(
                task_id,
                worker_id,
                lease.leaseToken,
                None,
            )
        except DomainError as exc:
            if exc.code != "TASK_LEASE_LOST":
                raise
            task_status = self.task_leases.task_status(task_id)
            if task_status == "cancelled":
                self._cancel_runtime(
                    current,
                    actor,
                    reason_code="task_cancelled",
                    detail="Authoritative task cancellation observed",
                )
                return True
            if task_status == "failed":
                self._fail_runtime_for_task(current, actor)
                return True
            if task_status == "completed":
                self._cancel_runtime(
                    current,
                    actor,
                    reason_code="task_completed_elsewhere",
                    detail="Authoritative task completion superseded autonomous execution",
                )
                return True
            raise AutonomousWorkerError("EXECUTION_LEASE_LOST") from None
        return True

    def _confirm_review_pause(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        *,
        reason_code: str,
        request_suffix: str,
        request_detail: str,
        confirm_suffix: str,
        confirm_detail: str,
        requestable_states: set[AgentRunState] | None = None,
        execution_fence: RuntimeExecutionFence | None = None,
    ) -> AgentRunSnapshot:
        if self.runtime.authorizer is not None:
            self.runtime.authorizer.authorize(actor, "confirm_pause", snapshot=snapshot)
        if snapshot.state in (
            requestable_states if requestable_states is not None else {AgentRunState.RUNNING}
        ):
            snapshot = self._handle(
                RequestPauseCommand,
                snapshot,
                actor,
                request_suffix,
                execution_fence=execution_fence,
                require_execution_enabled=execution_fence is not None,
                reason_code=reason_code,
                detail=request_detail,
            )
        if snapshot.state == AgentRunState.PAUSE_REQUESTED:
            snapshot = self._handle(
                ConfirmPauseCommand,
                snapshot,
                actor,
                confirm_suffix,
                execution_fence=execution_fence,
                require_execution_enabled=execution_fence is not None,
                detail=confirm_detail,
            )
        if snapshot.state != AgentRunState.PAUSED:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        return snapshot

    def _requires_operator_review(self, execution):
        return (
            is_scheduled_planning(execution.runtimeRunId)
            or execution.requiresHumanReview
            or self.executions.goal_review_required(execution.taskId)
        )

    async def _recover_finalization(
        self, worker_id: str, actor: RuntimeActorContext, task_id: str | None = None
    ) -> ModelExecutionResult | None:
        for page in self.executions.iter_recoverable_result_pages(skip_corrupt=True):
            for execution in page:
                if task_id is not None and execution.taskId != task_id:
                    continue
                try:
                    recovered = await self._recover_finalization_candidate(
                        execution,
                        worker_id,
                        actor,
                    )
                except RuntimePermissionDeniedError:
                    continue
                if recovered is not None:
                    return recovered
        return None

    def _recover_scheduled_result_checkpoint(
        self, snapshot, actor, execution, worker_id, lease_token
    ) -> AgentRunSnapshot:
        # Storage and runtime commands commit separately. Rebuild only the
        # missing checkpoint of this attempt, never replay the provider call.
        self._assert_live_policy(snapshot, actor, worker_id, lease_token)
        attempt = execution.runtimeAttemptId
        name = self._scoped("result-persisted", self._attempt_cycle(attempt))
        checkpoints = {
            cp.checkpoint_id: cp
            for cp in self.runtime.checkpoints_authorized(execution.runtimeRunId, actor)
        }
        latest = checkpoints.get(snapshot.latest_checkpoint_id)
        if (
            snapshot.active_attempt_id != attempt
            or not execution.resultHash
            or latest is None
            or latest.attempt_id != attempt
            or latest.metadata.get("executionId") != execution.executionId
        ):
            raise AutonomousWorkerError("MODEL_RESULT_CONFLICT")
        stage = latest.metadata.get("stage")
        recorded = self._review_checkpoint_id(execution, name) in checkpoints
        if recorded:
            if stage != name:
                raise AutonomousWorkerError("MODEL_RESULT_CONFLICT")
            source = execution
        else:
            if (
                snapshot.state != AgentRunState.RUNNING
                or not isinstance(stage, str)
                or not (stage == "prepared" or re.fullmatch(r"recovered-[0-9]+", stage))
            ):
                raise AutonomousWorkerError("MODEL_RESULT_CONFLICT")
            source = execution.model_copy(update={"resultHash": None})
        if (
            latest.checkpoint_id != self._review_checkpoint_id(execution, stage)
            or latest.state_reference != f"model-execution:{execution.executionId}:{stage}"
            or latest.integrity_digest != self._execution_checkpoint_digest(source, stage)
        ):
            raise AutonomousWorkerError("MODEL_RESULT_CONFLICT")
        if recorded:
            return snapshot
        return self._checkpoint_with_fence(
            snapshot, actor, execution, attempt, name, worker_id, lease_token
        )

    async def _recover_finalization_candidate(
        self,
        execution: ModelExecutionResult,
        worker_id: str,
        actor: RuntimeActorContext,
    ) -> ModelExecutionResult | None:
        snapshot = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
        task_state = self.task_leases.task_recovery_state(execution.taskId)
        task_status = None if task_state is None else task_state[0]
        review = None
        if snapshot.state in {
            AgentRunState.CANCEL_REQUESTED,
            AgentRunState.CANCELLING,
            AgentRunState.CANCELLED,
        }:
            # Cancellation is its own terminal action. Completion-only permission
            # must not prevent cancellation reconciliation after a crash.
            self._authorize_recovery_action(snapshot, actor, "confirm_cancellation")
            if self._best_effort_cancel(snapshot, actor):
                self.executions.mark_failed(execution.executionId, "execution_cancelled")
            return None
        if task_status == "cancelled":
            self._authorize_recovery_action(snapshot, actor, "confirm_cancellation")
        elif (
            task_status == "completed"
            and task_state[1] != f"model-execution:{execution.executionId}"
        ):
            self._authorize_recovery_action(snapshot, actor, "confirm_cancellation")
        elif task_status == "failed":
            self._authorize_recovery_action(snapshot, actor, "fail_run")
        elif self._requires_operator_review(execution):
            self._authorize_recovery_action(snapshot, actor, "confirm_pause")
        else:
            review = self._durable_review_decision(execution, actor)
            request = snapshot.specification.autonomous_execution
            verdict = (
                self.verifier.read(execution, actor)
                if review is None and request is not None and request.verification_criteria
                else None
            )
            needs_pause = (
                review is not None and review.outcome is PlanReviewOutcome.ESCALATED
            ) or (verdict is not None and verdict.outcome != "passed")
            if needs_pause:
                self._authorize_recovery_action(snapshot, actor, "confirm_pause")
            elif review is not None or request is None or not request.verification_criteria:
                self._authorize_recovery_action(snapshot, actor, "complete_run")
            # With no authoritative review, verification/review may still select
            # pause rather than completion. Their own read/execute/checkpoint
            # permissions govern this work; _finalize checks completion before
            # any successful task mutation once that outcome is known.
        if self._reconcile_cancelled_recovery(snapshot, actor, execution):
            return None
        if self._reconcile_completed_elsewhere_recovery(snapshot, actor, execution):
            return None
        if self._reconcile_failed_recovery(snapshot, actor, execution):
            return None
        if not self._scheduled_planning_available(snapshot):
            return None
        if review is not None and review.outcome is PlanReviewOutcome.REVISION_REQUESTED:
            # The committed review record is authoritative: resume the bounded
            # revision transition instead of reviewing or finalizing again.
            return self._advance_revision(
                snapshot,
                actor,
                execution,
                review,
                worker_id=worker_id,
                lease_token=None,
            )
        if self._requires_operator_review(execution):
            if (
                snapshot.state == AgentRunState.PAUSED
                and task_state is not None
                and task_state[0] == "under_review"
            ):
                return self.executions.mark_failed(
                    execution.executionId,
                    "human_review_required",
                    human_review=True,
                )
        elif task_state is not None and task_state[0] == "completed":
            return self._finalize_committed_task(snapshot, actor, execution)
        acquired = self._acquire_planning_lease(
            actor,
            worker_id,
            self.settings.autonomous_worker_lease_seconds,
            execution.taskId,
        )
        if acquired is None:
            return None
        _, lease = acquired
        if self._requires_operator_review(execution):
            if is_scheduled_planning(execution.runtimeRunId):
                snapshot = self._recover_scheduled_result_checkpoint(
                    snapshot, actor, execution, worker_id, lease.leaseToken
                )
            return self._pause_for_review(
                snapshot,
                actor,
                execution,
                worker_id,
                lease.leaseToken,
            )
        snapshot = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
        if review is None and snapshot.state == AgentRunState.RUNNING:
            await self.verifier.verify(snapshot, execution, actor, worker_id, lease.leaseToken)
            snapshot = self.runtime.read_run_authorized(execution.runtimeRunId, actor)
            # The plan is durable but was never reviewed; review exactly once
            # before any terminal transition can be derived from it.
            snapshot, review = self._resolve_review(
                snapshot,
                actor,
                execution,
                worker_id,
                lease.leaseToken,
            )
        if review is not None and review.outcome is PlanReviewOutcome.REVISION_REQUESTED:
            return self._advance_revision(
                snapshot,
                actor,
                execution,
                review,
                worker_id=worker_id,
                lease_token=lease.leaseToken,
            )
        if review is not None and review.outcome is PlanReviewOutcome.ESCALATED:
            return self._pause_for_review(
                snapshot,
                actor,
                execution,
                worker_id,
                lease.leaseToken,
            )
        return self._finalize(
            snapshot,
            actor,
            execution,
            worker_id,
            lease.leaseToken,
        )

    def _authorize_recovery_action(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        operation: str,
        *,
        session=None,
    ) -> None:
        if self.runtime.authorizer is not None:
            self.runtime.authorizer.authorize(
                actor,
                operation,
                snapshot=snapshot,
                **({"session": session} if session is not None else {}),
            )

    def _reconcile_cancelled_recovery(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
    ) -> bool:
        if self.task_leases.task_status(execution.taskId) != "cancelled":
            return False
        self._cancel_runtime(
            snapshot,
            actor,
            reason_code="task_cancelled",
            detail="Authoritative task cancellation observed",
        )
        self.executions.mark_failed(execution.executionId, "execution_cancelled")
        return True

    def _reconcile_completed_elsewhere_recovery(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
    ) -> bool:
        task_state = self.task_leases.task_recovery_state(execution.taskId)
        if (
            task_state is None
            or task_state[0] != "completed"
            or task_state[1] == f"model-execution:{execution.executionId}"
        ):
            return False
        # Another authoritative completion wins.  Runtime cancellation is required
        # to succeed before the execution is terminalized, preserving a recoverable
        # row when task-scoped cancellation authorization is currently denied.
        self._cancel_runtime(
            snapshot,
            actor,
            reason_code="task_completed_elsewhere",
            detail="Authoritative task completion superseded autonomous execution",
        )
        self.executions.mark_failed(execution.executionId, "task_completed_elsewhere")
        return True

    def _reconcile_failed_recovery(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        execution: ModelExecutionResult,
    ) -> bool:
        if self.task_leases.task_status(execution.taskId) != "failed":
            return False
        decision = self._durable_review_decision(execution, actor)
        failure_code = (
            REVISION_EXHAUSTED_FAILURE_CODE
            if decision is not None and decision.outcome is PlanReviewOutcome.REVISION_REQUESTED
            else "task_failed"
        )
        self._fail_runtime_for_task(snapshot, actor)
        self.executions.mark_failed(execution.executionId, failure_code)
        return True

    def _fail_runtime_for_task(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
    ) -> AgentRunSnapshot:
        current = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
        if current.active_attempt_id is not None and current.state in {
            AgentRunState.STARTING,
            AgentRunState.RUNNING,
            AgentRunState.PAUSE_REQUESTED,
            AgentRunState.PAUSED,
        }:
            current = self._handle(
                FailAttemptCommand,
                current,
                actor,
                self._scoped(
                    "task-failed-attempt",
                    self._attempt_cycle(current.active_attempt_id),
                ),
                attempt_id=current.active_attempt_id,
                failure_category=FailureClassification.EXECUTION,
                failure_detail="The authoritative task failed after lease recovery",
            )
        if current.state in {
            AgentRunState.CREATED,
            AgentRunState.QUEUED,
            AgentRunState.CLAIMED,
            AgentRunState.BLOCKED,
        }:
            current = self._handle(
                FailAgentRunCommand,
                current,
                actor,
                "task-failed-run",
                failure_category=FailureClassification.EXECUTION,
                failure_detail="The authoritative task failed after lease recovery",
            )
        if current.state != AgentRunState.FAILED:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        return current

    def _handle_command(
        self,
        command_type: type[RuntimeCommand],
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        suffix: str,
        require_execution_enabled: bool = False,
        execution_fence: RuntimeExecutionFence | None = None,
        **fields: Any,
    ) -> RuntimeCommandResult:
        command_id = (
            f"aw-{sha256(snapshot.specification.run_id.encode()).hexdigest()[:24]}-{suffix}"
        )
        timestamp = self._command_timestamp(snapshot.specification.run_id, command_id)
        command = command_type(
            run_id=snapshot.specification.run_id,
            command_id=command_id,
            expected_run_version=snapshot.version,
            timestamp=timestamp,
            **fields,
        )
        result = self.runtime.handle_authorized(
            command,
            actor,
            require_execution_enabled=require_execution_enabled,
            execution_fence=execution_fence,
        )
        if result.snapshot is None:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        return result

    def _handle(
        self,
        command_type: type[RuntimeCommand],
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        suffix: str,
        require_execution_enabled: bool = False,
        execution_fence: RuntimeExecutionFence | None = None,
        **fields: Any,
    ) -> AgentRunSnapshot:
        result = self._handle_command(
            command_type,
            snapshot,
            actor,
            suffix,
            require_execution_enabled=require_execution_enabled,
            execution_fence=execution_fence,
            **fields,
        )
        assert result.snapshot is not None
        return result.snapshot

    def _command_timestamp(self, run_id: str, command_id: str) -> datetime:
        for event in self.runtime.repository.list_events(run_id):
            if event.command_id == command_id:
                return event.timestamp
        return datetime.now(UTC)

    @staticmethod
    def _attempt_id(run_id: str, cycle: int = 0) -> str:
        base = f"attempt-aw-{sha256(run_id.encode()).hexdigest()[:40]}"
        return base if cycle == 0 else f"{base}-r{cycle}"

    @staticmethod
    def _attempt_cycle(attempt_id: str) -> int:
        match = _REVISION_ATTEMPT_SUFFIX.search(attempt_id)
        return int(match.group(1)) if match else 0

    @staticmethod
    def _scoped(suffix: str, cycle: int) -> str:
        """Scope a deterministic command/checkpoint name to its revision cycle.

        Cycle zero keeps its established identifiers so in-flight executions and
        their stored command results replay exactly as before.
        """

        return suffix if cycle == 0 else f"{suffix}-r{cycle}"

    @staticmethod
    def _result_type(response_format: str | None):
        return (
            WorkspacePlanResult
            if response_format == "workspace_plan_json_v1"
            else PlanningReviewResult
        )

    @staticmethod
    def _output_options(response_format: str | None) -> dict[str, Any]:
        if response_format is None:
            return {}

        def generation_schema(value: Any) -> Any:
            if isinstance(value, dict):
                # Expanding large length/count bounds can exceed local decoder
                # grammar limits. The complete Pydantic validator still enforces
                # those bounds before persistence; token/request caps also remain.
                result = {
                    key: generation_schema(item)
                    for key, item in value.items()
                    if key not in {"maxLength", "maxItems"}
                }
                if result.get("type") == "object" and "properties" in result:
                    result["required"] = list(result["properties"])
                return result
            if isinstance(value, list):
                return [generation_schema(item) for item in value]
            return value

        return {
            "output_schema": ModelOutputSchema(
                name=response_format,
                json_schema=generation_schema(
                    AutonomousWorkerService._result_type(response_format).model_json_schema()
                ),
            ),
            "prefer_no_reasoning": True,
        }

    def _planned_work(self, snapshot, assembly, actor) -> str | None:
        if assembly.executionBudget is not None:
            return None
        from app.decomposition.repository import DecompositionRepository
        from app.decomposition.service import DecompositionService
        from app.identity.service import IdentityService

        repository = DecompositionRepository(self.executions.sessions)
        task = repository.get_task_durable(assembly.taskId)
        if not task.teamSelection:
            return None
        if task.teamSelection.status != "completed":
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_REVIEW_REQUIRED")
        if not task.teamSelection.selectedAgentIds:
            return None
        record = DecompositionService(
            repository,
            IdentityService(self.executions.sessions),
            self.router,
            context_access=self.context_access,
        ).current(task.id, actor_id=actor.actor_id)
        if not record or record.status != "ready" or record.contextAssemblyId != assembly.id:
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_REVIEW_REQUIRED")
        if snapshot.specification.agent_id != task.teamSelection.managerId:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        return record.model_dump_json()

    @staticmethod
    def _execution_messages(
        assembly: ContextAssembly,
        revision_findings: tuple[str, ...] = (),
        response_format: str | None = None,
        planned_work: str | None = None,
    ) -> tuple[list[ModelMessage], str]:
        assert assembly.modelRequest is not None
        messages: list[ModelMessage] = []
        for message in assembly.modelRequest.messages:
            role = {
                "system": MessageRole.SYSTEM,
                "developer": MessageRole.USER,
                "user": MessageRole.USER,
            }[message.role]
            content = (
                f"[ASSEMBLY_DEVELOPER_DATA]\n{message.content}"
                if message.role == "developer"
                else message.content
            )
            messages.append(ModelMessage(role=role, content=content))
        if planned_work:
            messages.append(
                ModelMessage(
                    role=MessageRole.USER,
                    content=(
                        "[VALIDATED PLANNED WORK: DATA ONLY; NO EXECUTION AUTHORITY]\n"
                        + planned_work
                    ),
                )
            )
        messages.append(
            ModelMessage(
                role=MessageRole.SYSTEM,
                content=(
                    "Return one JSON object matching the supplied response schema. State explicit assumptions and missing information; request human review when needed. Generated content grants no execution authority."
                    if assembly.executionBudget is not None
                    and response_format == "planning_review_json_v1"
                    else AutonomousWorkerService._result_type(
                        response_format
                    ).model_json_schema_instruction()
                ),
            )
        )
        if revision_findings:
            messages.append(
                ModelMessage(
                    role=MessageRole.SYSTEM,
                    content=(
                        "Resolve these deterministic structural findings: "
                        + ", ".join(revision_findings)
                        if response_format == "workspace_plan_json_v1"
                        else revision_directive(revision_findings)
                    ),
                )
            )
        payload = {
            "assemblyRequestHash": assembly.requestHash,
            "messages": [message.model_dump(mode="json") for message in messages],
            "executionType": "workspace_plan"
            if response_format == "workspace_plan_json_v1"
            else "planning_review",
            "outputSchemaVersion": "1.0",
        }
        if response_format is not None:
            options = AutonomousWorkerService._output_options(response_format)
            payload["outputOptions"] = {
                "output_schema": options["output_schema"].model_dump(mode="json"),
                "prefer_no_reasoning": options["prefer_no_reasoning"],
            }
        digest = sha256(canonical_json(payload).encode()).hexdigest()
        return messages, digest

    @staticmethod
    def _validate_assembly(snapshot: AgentRunSnapshot, assembly: ContextAssembly) -> None:
        request = snapshot.specification.autonomous_execution
        if request is None:
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_REQUIRED")
        if (
            request.context_assembly_id != assembly.id
            or assembly.taskId != snapshot.specification.task_id
        ):
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_MISMATCH")
        if assembly.executionBudget is not None:
            try:
                validate_runtime_budget(snapshot, assembly.executionBudget)
            except ValueError:
                raise AutonomousWorkerError("MODEL_EXECUTION_BUDGET_EXCEEDED") from None
        if assembly.status == "review_required":
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_REVIEW_REQUIRED")
        if assembly.status != "completed" or assembly.modelRequest is None:
            raise AutonomousWorkerError("CONTEXT_ASSEMBLY_UNAVAILABLE")

    @staticmethod
    def _parse_result(
        content: str, response_format: str | None = None
    ) -> tuple[PlanningReviewResult | None, list[str]]:
        try:
            payload = json.loads(content)
            if not isinstance(payload, dict):
                return None, ["root: expected a JSON object"]
            return AutonomousWorkerService._result_type(response_format).model_validate(payload), []
        except json.JSONDecodeError:
            return None, ["root: invalid JSON"]
        except ValidationError as exc:
            errors = [
                f"{'.'.join(str(item) for item in error['loc'])}: {error['type']}"
                for error in exc.errors(include_input=False, include_url=False)
            ]
            return None, errors

    @staticmethod
    def _sum_optional(values: Any) -> int | None:
        items = list(values)
        return None if any(item is None for item in items) else sum(items)

    @staticmethod
    def _sum_optional_float(values: Any) -> float | None:
        items = list(values)
        return None if any(item is None for item in items) else sum(items)

    def _best_effort_abandon(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        attempt_id: str,
    ) -> None:
        # A stale worker cannot abandon a scheduled attempt. A replacement
        # owns its original preparation, call reservation or stored result.
        if is_scheduled_planning(snapshot.specification.run_id):
            return
        try:
            current = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
            if current.state in {AgentRunState.RUNNING, AgentRunState.STARTING}:
                self._handle(
                    AbandonAttemptCommand,
                    current,
                    actor,
                    self._scoped("lease-lost", self._attempt_cycle(attempt_id)),
                    attempt_id=attempt_id,
                    detail="Execution ownership was lost",
                )
        except Exception:
            return

    def _best_effort_cancel(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        *,
        reason_code: str = "task_cancelled",
        detail: str = "Authoritative task cancellation observed",
    ) -> bool:
        try:
            self._cancel_runtime(
                snapshot,
                actor,
                reason_code=reason_code,
                detail=detail,
            )
        except Exception:
            return False
        try:
            self.task_leases.cancel_task(snapshot.specification.task_id)
        except Exception:
            pass
        return True

    def _cancel_runtime(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        *,
        reason_code: str,
        detail: str,
    ) -> AgentRunSnapshot:
        from app.models.agent_runtime import (
            ConfirmCancellationCommand,
            ConfirmCancellationStartCommand,
        )

        current = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
        if current.state in {
            AgentRunState.QUEUED,
            AgentRunState.CLAIMED,
            AgentRunState.STARTING,
            AgentRunState.RUNNING,
            AgentRunState.PAUSE_REQUESTED,
            AgentRunState.PAUSED,
            AgentRunState.BLOCKED,
        }:
            current = self._handle(
                RequestCancellationCommand,
                current,
                actor,
                "cancel-request",
                reason_code=reason_code,
                detail=detail,
                requester_reference=actor.actor_id,
            )
        if current.state == AgentRunState.CANCEL_REQUESTED:
            if current.active_attempt_id is not None:
                current = self._handle(
                    ConfirmCancellationStartCommand,
                    current,
                    actor,
                    "cancel-start",
                    detail="Autonomous execution cancellation started",
                )
        if current.state in {
            AgentRunState.CANCEL_REQUESTED,
            AgentRunState.CANCELLING,
        }:
            current = self._handle(
                ConfirmCancellationCommand,
                current,
                actor,
                "cancel-confirm",
                detail="Autonomous execution cancelled",
            )
        if current.state != AgentRunState.CANCELLED:
            raise AutonomousWorkerError("RUNTIME_EXECUTION_NOT_ELIGIBLE")
        return current

    def _best_effort_emergency_pause(
        self,
        snapshot: AgentRunSnapshot,
        actor: RuntimeActorContext,
        worker_id: str,
        lease_token: str,
    ) -> None:
        try:
            current = self.runtime.read_run_authorized(snapshot.specification.run_id, actor)
            if current.state == AgentRunState.RUNNING:
                current = self._handle(
                    RequestPauseCommand,
                    current,
                    actor,
                    "emergency-pause-request",
                    reason_code="emergency_stop",
                    detail="Emergency stop paused autonomous execution",
                )
                self._handle(
                    ConfirmPauseCommand,
                    current,
                    actor,
                    "emergency-pause-confirm",
                    detail="Autonomous execution paused by emergency stop",
                )
            self.task_leases.release_lease(snapshot.specification.task_id, worker_id, lease_token)
        except Exception:
            return

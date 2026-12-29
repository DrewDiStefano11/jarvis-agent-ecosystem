"""Review saved planning output using the existing durable control plane."""

import re
from contextlib import nullcontext
from datetime import UTC, datetime
from hashlib import sha256
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import aliased

from app.agent_runtime.transitions import TERMINAL_STATES
from app.autonomous_worker.repository import ModelExecutionRepository
from app.context.assembler import deterministic_hash
from app.core.errors import DomainError
from app.db.models import (
    AgentRuntimeProcessedCommandRow,
    AgentRuntimeRunRow,
    ArtifactRow,
    AuditEventRow,
    ContextAssemblyRow,
    IdentityAgentRow,
    ModelExecutionRow,
    ResultArtifactContentRow,
    ResultReviewRow,
    SystemStateRow,
    TaskDependencyRow,
    TaskLeaseRow,
    TaskRow,
)
from app.models.agent_runtime import AgentRunState, canonical_json, stable_hash
from app.models.autonomous_worker import PlanningReviewResult
from app.models.context import (
    ContextSource,
    ContextSourceMetadata,
    ContextSourceType,
    ReviewedArtifactReference,
    TrustLevel,
)
from app.models.domain import Artifact, CreateTaskRequest, Task, TaskDependency
from app.models.result_review import (
    RecordResultFeedback,
    ResultFeedbackHistory,
    ResultFeedbackReceipt,
    ResultFeedbackTarget,
    ResultReviewItem,
    ResultReviewReceipt,
    ReviewedArtifact,
)
from app.repositories.sqlalchemy import SqlAlchemyRepository
from app.self_improvement.repository import ImprovementRecordRow
from app.self_improvement.scheduled_planning import (
    has_scheduled_review_binding,
    is_scheduled_planning,
)
from app.services.task_creation import prepare_task_creation

FEEDBACK_KIND = "result_feedback"
FEEDBACK_EVENT = "result.feedback_recorded"
MAX_REVIEW_FEEDBACK = 32


def conflict(message):
    raise DomainError("RESULT_REVIEW_CONFLICT", message, 409)


def utc(value):
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def candidate_rows(session, query):
    """Page storage candidates; permission filtering must precede the UI limit."""
    offset = 0
    while True:
        rows = session.execute(query.offset(offset).limit(100)).all()
        yield from rows
        if len(rows) < 100:
            return
        offset += len(rows)


class ResultReviewService:
    def __init__(self, sessions, identity, runtime, task_leases):
        self.sessions = sessions
        self.identity = identity
        self.runtime = runtime
        self.task_leases = task_leases

    def authorize(self, actor_id, task_id, *, review=False, session=None):
        keys = ("results.read", "results.review") if review else ("results.read",)
        for key in keys:
            if not self.identity.check_permission_resource_access(
                actor_id, key, "task", task_id, session=session
            ).allowed:
                raise DomainError(
                    "RESULT_REVIEW_PERMISSION_DENIED",
                    "Result access is not authorized for this task.",
                    403,
                )

    def _position(self, session, row, command=None):
        from app.goal_planning.guards import requires_goal_review

        scheduled = is_scheduled_planning(row.runtime_run_id)

        execution = ModelExecutionRepository._contract(row)
        task_row = session.scalar(
            select(TaskRow).where(TaskRow.id == row.task_id).with_for_update()
        )
        target = session.scalar(
            select(IdentityAgentRow)
            .where(IdentityAgentRow.id == row.target_agent_id)
            .with_for_update()
        )
        if (
            execution.stage != "human_review_required"
            or not isinstance(execution.result, PlanningReviewResult)
            or not (
                scheduled
                or execution.requiresHumanReview
                or requires_goal_review(session, row.task_id)
            )
            or target is None
            or not target.is_enabled
            or target.lifecycle_state != "active"
            or task_row is None
            or task_row.status != "under_review"
        ):
            conflict("Only an intact paused planning result can be reviewed.")
        aggregate = self.runtime._load_current(row.runtime_run_id)
        snapshot = aggregate.snapshot
        if (
            snapshot.state != AgentRunState.PAUSED
            or snapshot.pause_reason is None
            or snapshot.pause_reason.code != "model_result_review_required"
            or snapshot.pause_reason.resume_state != AgentRunState.RUNNING
            or snapshot.specification.task_id != row.task_id
            or snapshot.specification.agent_id != row.target_agent_id
            or snapshot.active_attempt_id != row.runtime_attempt_id
        ):
            conflict("The native runtime no longer matches the saved result.")
        checkpoint = next(
            (
                entry
                for entry in aggregate.checkpoints
                if entry.checkpoint_id == snapshot.latest_checkpoint_id
            ),
            None,
        )
        name = None if checkpoint is None else checkpoint.metadata.get("stage")
        if not isinstance(name, str) or not (
            name == "result-persisted" or name.startswith("result-persisted-")
        ):
            conflict("The latest checkpoint does not identify a persisted result.")
        digest = (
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
        if (
            checkpoint.attempt_id != execution.runtimeAttemptId
            or checkpoint.metadata.get("executionId") != execution.executionId
            or checkpoint.state_reference != f"model-execution:{execution.executionId}:{name}"
            or checkpoint.integrity_digest != digest
        ):
            conflict("Saved-result checkpoint integrity failed.")
        task = Task.model_validate(task_row.payload)
        if scheduled and not has_scheduled_review_binding(session, snapshot.specification, task):
            conflict("The scheduled planning binding differs from the saved result.")
        assembly = session.get(ContextAssemblyRow, execution.contextAssemblyId)
        fingerprint = deterministic_hash(
            {
                "id": task.id,
                "projectId": task.projectId,
                "request": task.request,
                "title": task.title,
                "description": task.description,
            }
        )
        if (
            assembly is None
            or assembly.task_id != task.id
            or assembly.payload.get("taskInputFingerprint") != fingerprint
        ):
            conflict("The task scope differs from the saved model context.")
        if command is not None and (
            command.run_id != row.runtime_run_id
            or command.expected_result_hash != row.result_hash
            or command.expected_checkpoint_id != snapshot.latest_checkpoint_id
            or command.expected_run_version != snapshot.version
            or utc(command.expected_task_updated_at) != utc(task_row.updated_at)
        ):
            conflict("Review position changed. Refresh the saved result.")
        return execution, task_row, task, snapshot

    def pending(self, actor_id):
        with self.sessions() as session:
            rows = candidate_rows(
                session,
                select(ModelExecutionRow)
                .where(ModelExecutionRow.stage == "human_review_required")
                .order_by(
                    ModelExecutionRow.updated_at.desc(), ModelExecutionRow.execution_id.desc()
                ),
            )
            items = []
            for (row,) in rows:
                if not self.identity.check_permission_resource_access(
                    actor_id, "results.read", "task", row.task_id, session=session
                ).allowed:
                    continue
                if row.result_json is None or "steps" in row.result_json:
                    continue
                try:
                    execution, task_row, task, snapshot = self._position(session, row)
                except DomainError as error:
                    if error.code != "RESULT_REVIEW_CONFLICT":
                        raise
                    continue
                items.append(
                    ResultReviewItem(
                        execution=execution,
                        taskTitle=task.title,
                        taskUpdatedAt=utc(task_row.updated_at),
                        runVersion=snapshot.version,
                        checkpointId=snapshot.latest_checkpoint_id,
                        canDraftDevelopment=is_scheduled_planning(row.runtime_run_id),
                    )
                )
                if len(items) == 100:
                    break
            return items

    def _fence(self, session, row):
        state = session.get(SystemStateRow, 1)
        if state is None or state.emergency_stop:
            raise DomainError(
                "EMERGENCY_STOP_ACTIVE", "Emergency stop blocks result finalization.", 423
            )
        if session.scalar(select(TaskLeaseRow).where(TaskLeaseRow.task_id == row.task_id)):
            conflict("The task still has a worker lease.")
        runs = session.scalars(select(AgentRuntimeRunRow)).all()
        descendants = {row.runtime_run_id}
        # A bounded native lineage closure prevents accepting a parent while its
        # descendants remain live. Corrupt cycles fail closed through the ledger.
        for _ in range(len(runs)):
            found = {entry.run_id for entry in runs if entry.parent_run_id in descendants}
            if found <= descendants:
                break
            descendants |= found
        terminal = {state.value for state in TERMINAL_STATES}
        for entry in runs:
            if (
                entry.run_id != row.runtime_run_id
                and entry.state not in terminal
                and (entry.task_id == row.task_id or entry.run_id in descendants)
            ):
                conflict("Related runtime work must finish before result finalization.")
        tasks = session.scalars(select(TaskRow)).all()
        child_ids = {row.task_id}
        for _ in range(len(tasks)):
            found = {entry.id for entry in tasks if entry.parent_task_id in child_ids}
            if found <= child_ids:
                break
            child_ids |= found
        if any(
            entry.id != row.task_id
            and entry.id in child_ids
            and entry.status not in {"completed", "failed", "cancelled"}
            for entry in tasks
        ):
            conflict("Child task work must finish before result finalization.")

    def decide(self, actor_id, command):
        if actor_id != command.actor_reference:
            raise DomainError(
                "RESULT_REVIEW_PERMISSION_DENIED", "Review actor does not match.", 403
            )
        with self.sessions() as session:
            row = session.get(ModelExecutionRow, command.execution_id)
            if row is None:
                raise DomainError("MODEL_EXECUTION_NOT_FOUND", "Saved result was not found.", 404)
            self.authorize(actor_id, row.task_id, review=True, session=session)
            if row.runtime_run_id != command.run_id:
                conflict("Review run does not match the execution.")
        # Native replay checks the complete original command hash and actor.
        existing = self.runtime._assert_idempotency(command.run_id, command.command_id, command)
        if existing is not None:
            return self.receipt(actor_id, command.execution_id)

        def effects(session):
            row = session.get(ModelExecutionRow, command.execution_id)
            self.authorize(actor_id, row.task_id, review=True, session=session)
            execution, task_row, task, _ = self._position(session, row, command)
            self._fence(session, row)
            now = datetime.now(UTC)
            review_id = f"review-{uuid4().hex}"
            artifact_id = f"artifact-{uuid4().hex}" if command.decision == "accept" else None
            correction = None
            development = None
            if command.development_request is not None:
                if not is_scheduled_planning(row.runtime_run_id):
                    conflict("Development handoff requires an accepted scheduled improvement plan.")
                development = prepare_task_creation(
                    CreateTaskRequest(
                        title=("Develop: " + task.title)[:160],
                        description=command.development_request.strip(),
                        projectId=task.projectId,
                    )
                )
                development.id = "task-improve-dev-" + stable_hash(row.execution_id)[:32]
                development.parentTaskId = task.id
                development.dependencies = [TaskDependency(taskId=task.id, type="requires")]
                development.statusMessage = "Awaiting development approval"
                session.add(SqlAlchemyRepository._task_row(development))
                session.flush()
                session.add(
                    TaskDependencyRow(
                        task_id=development.id,
                        dependency_task_id=task.id,
                        dependency_type="requires",
                    )
                )
                task.childTaskIds.append(development.id)
            if command.decision == "request_changes":
                correction = prepare_task_creation(
                    CreateTaskRequest(
                        title=("Revise: " + task.title)[:160],
                        description=command.revised_request,
                        correctionOfTaskId=task.id,
                    ),
                    task,
                )
                correction_row = SqlAlchemyRepository._task_row(correction)
                session.add(correction_row)
                # Native audit rows reference the correction task; SQLAlchemy
                # mappings have no ORM relationship to order these inserts.
                session.flush([correction_row])
            receipt = ResultReviewReceipt(
                id=review_id,
                executionId=row.execution_id,
                taskId=task.id,
                actorId=actor_id,
                commandId=command.command_id,
                decision=command.decision,
                resultHash=row.result_hash,
                artifactId=artifact_id,
                correctionTaskId=None if correction is None else correction.id,
                developmentTaskId=None if development is None else development.id,
                reviewedAt=now,
            )
            review = ResultReviewRow(
                id=review_id,
                execution_id=row.execution_id,
                actor_id=actor_id,
                command_id=command.command_id,
                result_hash=row.result_hash,
                decision=command.decision,
                reason=command.reason,
                payload=receipt.model_dump(mode="json"),
                created_at=now,
            )
            session.add(review)
            if artifact_id:
                artifact = Artifact(
                    id=artifact_id,
                    taskId=task.id,
                    name=task.title[:200],
                    type="planning_review_json_v1",
                    summary=execution.result.summary,
                    simulatedPath="",
                    createdAt=now,
                )
                session.add(
                    ArtifactRow(
                        id=artifact.id,
                        task_id=task.id,
                        producing_agent_id=None,
                        name=artifact.name,
                        artifact_type=artifact.type,
                        description=artifact.summary,
                        content_reference=f"reviewed-result:{execution.executionId}",
                        metadata_json={"resultHash": row.result_hash, "reviewId": review_id},
                        version="1.0.0",
                        schema_version="1.0",
                        payload=artifact.model_dump(mode="json"),
                        created_at=now,
                        updated_at=now,
                    )
                )
                session.flush([review])
                session.flush()
                session.add(
                    ResultArtifactContentRow(
                        artifact_id=artifact_id,
                        review_id=review_id,
                        content=canonical_json(row.result_json),
                        content_hash=row.result_hash,
                    )
                )
                task.artifactIds.append(artifact_id)
            task.status = {
                "accept": "completed",
                "request_changes": "revision_requested",
                "reject": "cancelled",
            }[command.decision]
            task.statusMessage = {
                "accept": "Saved result accepted",
                "request_changes": "Changes requested; a new draft is ready",
                "reject": "Saved result rejected",
            }[command.decision]
            task.updatedAt = now
            task.completedAt = now if command.decision != "request_changes" else None
            task.progress = 100 if command.decision == "accept" else task.progress
            task.error = None
            task_row.status, task_row.status_message = task.status, task.statusMessage
            task_row.progress, task_row.completed_at = task.progress, task.completedAt
            task_row.updated_at, task_row.error = now, None
            task_row.payload = task.model_dump(mode="json")
            row.stage = "completed" if command.decision == "accept" else "failed"
            row.failure_code = (
                None if command.decision == "accept" else "operator_" + command.decision
            )
            row.updated_at = now
            self.task_leases._add_event(
                session,
                "result.reviewed",
                "Operator finalized saved planning result",
                task_id=task.id,
                previous="under_review",
                new=task.status,
                actor_identity_id=actor_id,
                payload={
                    "reviewId": review_id,
                    "executionId": row.execution_id,
                    "resultHash": row.result_hash,
                    "decision": command.decision,
                    "artifactId": artifact_id,
                    "correctionTaskId": receipt.correctionTaskId,
                    **({"developmentTaskId": development.id} if development else {}),
                },
            )
            if development is not None:
                self.task_leases._add_event(
                    session,
                    "task.created",
                    "Created operator-requested development draft",
                    task_id=development.id,
                    new="queued",
                    actor_identity_id=actor_id,
                    payload={"task": development.model_dump(mode="json")},
                )
            if correction is not None:
                self.task_leases._add_event(
                    session,
                    "task.created",
                    "Created operator-requested correction draft",
                    task_id=correction.id,
                    new="queued",
                    actor_identity_id=actor_id,
                    payload={"task": correction.model_dump(mode="json")},
                )

        # The native authorizer runs before replay/version checks under the same
        # write fence, including a concurrent identical-command replay.
        def authorize_commit(session, snapshot):
            self.authorize(actor_id, snapshot.specification.task_id, review=True, session=session)

        with self.runtime.repository.authorize_commits(authorize_commit):
            self.runtime.finalize_model_review(command, domain_effects=effects)
        return self.receipt(actor_id, command.execution_id)

    def receipt(self, actor_id, execution_id):
        with self.sessions() as session:
            row = session.scalar(
                select(ResultReviewRow).where(ResultReviewRow.execution_id == execution_id)
            )
            if row is None:
                conflict("The review receipt is missing.")
            receipt = ResultReviewReceipt.model_validate(row.payload)
            self.authorize(actor_id, receipt.taskId, session=session)
            return receipt

    def _feedback_target(self, session, actor_id, execution_id, *, review=False):
        row = session.get(ModelExecutionRow, execution_id)
        if row is None:
            raise DomainError("MODEL_EXECUTION_NOT_FOUND", "Saved result was not found.", 404)
        self.authorize(actor_id, row.task_id, review=review, session=session)
        if review and actor_id == row.target_agent_id:
            raise DomainError(
                "RESULT_REVIEW_PERMISSION_DENIED", "Feedback requires an independent reviewer.", 403
            )
        saved = session.scalar(
            select(ResultReviewRow).where(ResultReviewRow.execution_id == execution_id)
        )
        if saved is None:
            conflict("Feedback requires a saved review decision.")
        try:
            receipt = ResultReviewReceipt.model_validate(saved.payload)
        except ValidationError:
            conflict("Saved review receipt integrity failed.")
        execution = ModelExecutionRepository._contract(row)
        processed = session.get(
            AgentRuntimeProcessedCommandRow, (row.runtime_run_id, saved.command_id)
        )
        if (
            not isinstance(execution.result, PlanningReviewResult)
            or receipt.id != saved.id
            or receipt.taskId != row.task_id
            or receipt.executionId != execution_id
            or receipt.actorId != saved.actor_id
            or receipt.commandId != saved.command_id
            or receipt.decision != saved.decision
            or receipt.reviewedAt != utc(saved.created_at)
            or receipt.resultHash != row.result_hash
            or receipt.resultHash != saved.result_hash
            or re.fullmatch(r"[a-f0-9]{64}", execution.executionRequestHash) is None
            or processed is None
            or processed.command_type != "review_result"
            or processed.verified_actor_id != saved.actor_id
            or re.fullmatch(r"[a-f0-9]{64}", processed.command_hash) is None
        ):
            conflict("Saved review receipt or command integrity failed.")
        events = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.task_id == receipt.taskId,
                AuditEventRow.event_type == "result.reviewed",
                AuditEventRow.payload["payload"]["reviewId"].as_string() == receipt.id,
            )
            .limit(2)
        ).all()
        if (
            len(events) != 1
            or events[0].actor != receipt.actorId
            or events[0].payload.get("payload")
            != {
                "reviewId": receipt.id,
                "executionId": receipt.executionId,
                "resultHash": receipt.resultHash,
                "decision": receipt.decision,
                "artifactId": receipt.artifactId,
                "correctionTaskId": receipt.correctionTaskId,
            }
        ):
            conflict("Saved review audit evidence changed.")
        return ResultFeedbackTarget(
            taskId=receipt.taskId,
            executionId=receipt.executionId,
            executionRequestHash=execution.executionRequestHash,
            reviewId=receipt.id,
            resultHash=receipt.resultHash,
            reviewDigest=stable_hash([receipt.model_dump(mode="json"), processed.command_hash]),
            decision=receipt.decision,
        )

    @staticmethod
    def _feedback_id(receipt):
        return stable_hash(["result-feedback-v1", receipt.model_dump(mode="json", exclude={"id"})])

    @staticmethod
    def _feedback_bucket(review):
        return stable_hash(["result-feedback-review-v1", review.reviewId])

    @staticmethod
    def _feedback_pointer(receipt):
        return {
            "reviewId": receipt.review.reviewId,
            "executionId": receipt.review.executionId,
            "feedbackId": receipt.id,
        }

    def _feedback_history(self, session, target):
        rows = session.scalars(
            select(ImprovementRecordRow)
            .where(
                ImprovementRecordRow.kind == FEEDBACK_KIND,
                ImprovementRecordRow.baseline_id == self._feedback_bucket(target),
            )
            .limit(MAX_REVIEW_FEEDBACK + 1)
        ).all()
        events = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.task_id == target.taskId,
                AuditEventRow.event_type == FEEDBACK_EVENT,
                AuditEventRow.payload["payload"]["reviewId"].as_string() == target.reviewId,
            )
            .limit(MAX_REVIEW_FEEDBACK + 1)
        ).all()
        if len(rows) != len(events) or len(rows) > MAX_REVIEW_FEEDBACK:
            conflict("Feedback history is incomplete or exceeds its bound.")
        records, successors, commands = {}, {}, set()
        for row in rows:
            try:
                receipt = ResultFeedbackReceipt.model_validate(row.payload)
            except ValidationError:
                conflict("Feedback record integrity failed.")
            if (
                receipt.review != target
                or row.id != receipt.id
                or self._feedback_id(receipt) != receipt.id
                or utc(row.created_at) != utc(receipt.recordedAt)
                or receipt.supersedes in successors
                or (receipt.actorId, receipt.commandId) in commands
            ):
                conflict("Feedback history integrity failed.")
            records[receipt.id] = receipt
            successors[receipt.supersedes] = receipt
            commands.add((receipt.actorId, receipt.commandId))
        verified = set()
        for event in events:
            identity = event.payload.get("payload", {}).get("feedbackId")
            if not isinstance(identity, str) or identity in verified or identity not in records:
                conflict("Feedback audit evidence changed.")
            receipt = records[identity]
            if event.actor != receipt.actorId or event.payload["payload"] != self._feedback_pointer(
                receipt
            ):
                conflict("Feedback audit evidence changed.")
            verified.add(identity)
        history, predecessor = [], None
        while predecessor in successors and len(history) < len(records):
            current = successors[predecessor]
            history.append(current)
            predecessor = current.id
        if len(history) != len(records):
            conflict("Feedback history has disconnected supersession.")
        return tuple(history)

    def feedback_history(self, actor_id, execution_id):
        with self.sessions() as session:
            if session.get_bind().dialect.name == "sqlite":
                session.execute(text("BEGIN"))
            target = self._feedback_target(session, actor_id, execution_id)
            return ResultFeedbackHistory(
                review=target, entries=self._feedback_history(session, target)
            )

    def record_feedback(self, actor_id, execution_id, command: RecordResultFeedback):
        with self.task_leases._write() as session:
            state = session.scalar(
                select(SystemStateRow).where(SystemStateRow.id == 1).with_for_update()
            )
            review = self._feedback_target(session, actor_id, execution_id, review=True)
            if command.review != review:
                conflict("Feedback review or result changed. Refresh the exact review.")
            history = self._feedback_history(session, review)
            for saved in history:
                if (saved.actorId, saved.commandId) == (actor_id, command.commandId):
                    if saved.model_dump(include=set(RecordResultFeedback.model_fields)) != (
                        command.model_dump()
                    ):
                        conflict("Feedback command ID was used for different evidence.")
                    return saved
            if state is None or state.emergency_stop:
                raise DomainError("EMERGENCY_STOP_ACTIVE", "Emergency stop blocks feedback.", 423)
            current = history[-1].id if history else None
            if command.supersedes != current:
                conflict("Feedback supersession requires the exact current receipt.")
            if len(history) >= MAX_REVIEW_FEEDBACK:
                conflict("Feedback history reached its bound.")
            feedback = ResultFeedbackReceipt(
                **command.model_dump(), id="0" * 64, actorId=actor_id, recordedAt=datetime.now(UTC)
            )
            feedback = feedback.model_copy(update={"id": self._feedback_id(feedback)})
            session.add(
                ImprovementRecordRow(
                    id=feedback.id,
                    kind=FEEDBACK_KIND,
                    baseline_id=self._feedback_bucket(review),
                    created_at=feedback.recordedAt,
                    payload=feedback.model_dump(mode="json"),
                )
            )
            self.task_leases._add_event(
                session,
                FEEDBACK_EVENT,
                "Operator recorded structured result feedback",
                task_id=review.taskId,
                actor_identity_id=actor_id,
                payload=self._feedback_pointer(feedback),
                source="result-review",
            )
        self.task_leases.repository.refresh_event_cursor()
        return feedback

    def artifact_content(self, actor_id, artifact_id):
        with self.sessions() as session:
            artifact = session.get(ArtifactRow, artifact_id)
            if artifact is None:
                raise DomainError("ARTIFACT_NOT_FOUND", "Result artifact was not found.", 404)
            self.authorize(actor_id, artifact.task_id, session=session)
            content = session.get(ResultArtifactContentRow, artifact_id)
            if (
                content is None
                or sha256(content.content.encode()).hexdigest() != content.content_hash
            ):
                conflict("Result artifact integrity failed.")
            review = session.get(ResultReviewRow, content.review_id)
            if (
                review is None
                or review.result_hash != content.content_hash
                or artifact.metadata_json.get("resultHash") != content.content_hash
            ):
                conflict("Result artifact provenance failed.")
            return content.content

    def authorize_context_references(self, actor_id, references):
        """Recheck live access to frozen source tasks without rereading knowledge."""
        if not references:
            return
        if actor_id is None:
            raise DomainError(
                "RESULT_REVIEW_PERMISSION_DENIED", "An authenticated reader is required.", 403
            )
        with self.sessions() as session:
            for reference in references:
                self.authorize(actor_id, reference.sourceTaskId, session=session)

    def visible_contexts(self, actor_id, assemblies):
        visible = []
        for assembly in assemblies:
            try:
                self.authorize_context_references(actor_id, assembly.reviewedArtifactReferences)
            except DomainError as exc:
                if exc.code != "RESULT_REVIEW_PERMISSION_DENIED":
                    raise
            else:
                visible.append(assembly)
        return visible

    def context_sources(
        self, actor_id, artifact_ids, *, project_id, allow_cross_project=False, session=None
    ):
        """Resolve explicit accepted outputs as untrusted reference data, never authority."""
        if not artifact_ids:
            return [], []
        if actor_id is None:
            raise DomainError(
                "RESULT_REVIEW_PERMISSION_DENIED", "An authenticated reader is required.", 403
            )
        if len(artifact_ids) > 4 or len(set(artifact_ids)) != len(artifact_ids):
            raise DomainError(
                "CONTEXT_REVIEWED_ARTIFACT_LIMIT", "Select at most four distinct artifacts.", 422
            )
        sources, references = [], []
        with self.sessions() if session is None else nullcontext(session) as session:
            for artifact_id in artifact_ids:
                artifact = session.get(ArtifactRow, artifact_id)
                if artifact is None:
                    raise DomainError("ARTIFACT_NOT_FOUND", "Result artifact was not found.", 404)
                self.authorize(actor_id, artifact.task_id, session=session)
                task = session.get(TaskRow, artifact.task_id)
                content = session.get(ResultArtifactContentRow, artifact_id)
                if (
                    content is None
                    or sha256(content.content.encode()).hexdigest() != content.content_hash
                ):
                    conflict("Result artifact integrity failed.")
                review = session.get(ResultReviewRow, content.review_id)
                execution = (
                    None if review is None else session.get(ModelExecutionRow, review.execution_id)
                )
                if task is None or review is None or execution is None:
                    conflict("Result artifact provenance failed.")
                try:
                    receipt = ResultReviewReceipt.model_validate(review.payload)
                except ValueError:
                    conflict("Result artifact provenance failed.")
                expected = content.content_hash
                if (
                    review.decision != "accept"
                    or receipt.decision != "accept"
                    or receipt.id != review.id
                    or receipt.artifactId != artifact_id
                    or receipt.taskId != artifact.task_id
                    or execution.task_id != artifact.task_id
                    or receipt.executionId != execution.execution_id
                    or receipt.actorId != review.actor_id
                    or receipt.commandId != review.command_id
                    or receipt.reviewedAt != utc(review.created_at)
                    or execution.stage != "completed"
                    or receipt.resultHash != expected
                    or review.result_hash != expected
                    or execution.result_hash != expected
                    or sha256(canonical_json(execution.result_json).encode()).hexdigest()
                    != expected
                    or artifact.metadata_json.get("resultHash") != expected
                    or artifact.metadata_json.get("reviewId") != review.id
                    or artifact.content_reference != f"reviewed-result:{execution.execution_id}"
                ):
                    conflict("Result artifact provenance failed.")
                if task.project_id != project_id and not allow_cross_project:
                    raise DomainError(
                        "CONTEXT_REVIEWED_ARTIFACT_PROJECT",
                        "Source artifact belongs to another project.",
                        403,
                    )
                reference = ReviewedArtifactReference(
                    artifactId=artifact_id,
                    sourceTaskId=artifact.task_id,
                    reviewId=review.id,
                    executionId=execution.execution_id,
                    resultHash=expected,
                )
                # Bind review provenance into the context bytes and source digest.
                text = canonical_json(
                    {
                        "provenance": reference.model_dump(mode="json"),
                        "trust": "prior_model_output",
                        "acceptanceDoesNotVerifyClaims": True,
                        "result": execution.result_json,
                    }
                )
                if len(text) > 200_000:
                    # Valid saved results can exceed one ContextSource's bound.
                    # Refuse before Pydantic constructs an exception with source bytes.
                    raise DomainError(
                        "CONTEXT_REVIEWED_ARTIFACT_TOO_LARGE",
                        "The saved result exceeds the context-source size limit.",
                        422,
                    )
                sources.append(
                    ContextSource(
                        sourceId=f"reviewed-{artifact_id}",
                        sourceType=ContextSourceType.PRIOR_MODEL_OUTPUT,
                        trustLevel=TrustLevel.PRIOR_MODEL_OUTPUT,
                        title="Accepted prior model output (reference data only)",
                        content=text,
                        contentHash=sha256(text.encode()).hexdigest(),
                        metadata=ContextSourceMetadata(
                            projectId=task.project_id,
                            approved=True,
                            truncationAllowed=False,
                            exactPreservationRequired=True,
                        ),
                    )
                )
                references.append(reference)
        return sources, references

    def context_sources_for_task(
        self, actor_id, task_id, artifact_ids, *, allow_cross_project=False
    ):
        """Reuse only explicit native requires edges; never discover model-selected tasks."""
        prerequisite = aliased(TaskRow)
        with self.sessions() as session:
            task = session.get(TaskRow, task_id)
            if task is None:
                raise DomainError("TASK_NOT_FOUND", "The destination task was not found.", 404)
            project_id = task.project_id
            dependencies = session.execute(
                select(TaskDependencyRow, prerequisite)
                .outerjoin(prerequisite, prerequisite.id == TaskDependencyRow.dependency_task_id)
                .where(
                    TaskDependencyRow.task_id == task_id,
                    TaskDependencyRow.dependency_type == "requires",
                )
                .order_by(TaskDependencyRow.dependency_task_id)
                .limit(65)
            ).all()
            if len(dependencies) > 64:
                raise DomainError(
                    "CONTEXT_PREREQUISITE_LIMIT", "Prerequisite scan exceeds its bound.", 422
                )
            if dependencies and actor_id is None:
                raise DomainError(
                    "RESULT_REVIEW_PERMISSION_DENIED", "An authenticated reader is required.", 403
                )
            # Protect status/project facts even when no accepted artifact exists.
            for dependency, _ in dependencies:
                self.authorize(actor_id, dependency.dependency_task_id, session=session)
            for _, source_task in dependencies:
                if source_task is None or source_task.status != "completed":
                    raise DomainError(
                        "CONTEXT_PREREQUISITE_PENDING", "A required task has not completed.", 409
                    )
                if source_task.project_id != project_id:
                    raise DomainError(
                        "CONTEXT_PREREQUISITE_PROJECT",
                        "Prerequisite knowledge requires the same project.",
                        403,
                    )
            ids = [row.dependency_task_id for row, _ in dependencies]
            automatic = (
                session.scalars(
                    select(ArtifactRow.id)
                    .join(
                        ResultArtifactContentRow,
                        ResultArtifactContentRow.artifact_id == ArtifactRow.id,
                    )
                    .join(ResultReviewRow, ResultReviewRow.id == ResultArtifactContentRow.review_id)
                    .where(ArtifactRow.task_id.in_(ids), ResultReviewRow.decision == "accept")
                    .order_by(ArtifactRow.task_id, ArtifactRow.created_at.desc(), ArtifactRow.id)
                    .limit(5)
                ).all()
                if ids
                else []
            )
        selected = list(dict.fromkeys([*artifact_ids, *automatic]))
        return self.context_sources(
            actor_id, selected, project_id=project_id, allow_cross_project=allow_cross_project
        )

    def artifacts(self, actor_id):
        with self.sessions() as session:
            rows = candidate_rows(
                session,
                select(ArtifactRow, ResultReviewRow)
                .join(
                    ResultArtifactContentRow, ResultArtifactContentRow.artifact_id == ArtifactRow.id
                )
                .join(ResultReviewRow, ResultReviewRow.id == ResultArtifactContentRow.review_id)
                .order_by(ArtifactRow.created_at.desc(), ArtifactRow.id.desc()),
            )
            items = []
            for artifact, review in rows:
                if not self.identity.check_permission_resource_access(
                    actor_id, "results.read", "task", artifact.task_id, session=session
                ).allowed:
                    continue
                items.append(
                    ReviewedArtifact(
                        id=artifact.id,
                        taskId=artifact.task_id,
                        name=artifact.name,
                        summary=artifact.description,
                        createdAt=utc(artifact.created_at),
                        resultHash=review.result_hash,
                        review=ResultReviewReceipt.model_validate(review.payload),
                    )
                )
                if len(items) == 100:
                    break
            return items

    def task_executions(self, actor_id, task_id):
        with self.sessions() as session:
            self.authorize(actor_id, task_id, session=session)
            rows = session.scalars(
                select(ModelExecutionRow)
                .where(ModelExecutionRow.task_id == task_id)
                .order_by(ModelExecutionRow.created_at.desc())
                .limit(20)
            )
            return [ModelExecutionRepository._contract(row) for row in rows]

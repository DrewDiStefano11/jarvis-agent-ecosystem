from __future__ import annotations

import json
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from uuid import uuid4

from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import DomainError
from app.core.transitions import ACTIVE_STATES
from app.db.models import (
    AgentRow,
    ApprovalRow,
    ArtifactRow,
    AuditEventRow,
    ContextAssemblyRow,
    DepartmentRow,
    IdempotencyRecordRow,
    NotificationRow,
    OutboxEventRow,
    SystemStateRow,
    TaskAgentRow,
    TaskAttemptRow,
    TaskBlockerRow,
    TaskDependencyRow,
    TaskLeaseRow,
    TaskRow,
    WorkflowCheckpointRow,
    WorkflowRunRow,
)
from app.goals.repository import persist_goal
from app.models.context import ContextAssemblerStatus, ContextAssembly
from app.models.domain import Agent, Approval, Artifact, AuditEvent, Department, Notification, Task
from app.models.goals import Goal
from app.services.seed import build_seed
from app.services.task_creation import validate_correction_source
from app.services.unit_of_work import UnitOfWork

SEED_VERSION = "2.0"


@dataclass(frozen=True)
class IdempotencyClaim:
    response: tuple[int, dict[str, Any]] | None
    owned: bool
    lease_expires_at: datetime | None = None


@dataclass(frozen=True)
class IdempotencyResult:
    key: str
    command: str
    payload: Any
    status: int
    body: dict[str, Any]
    lease_expires_at: datetime
    resource_id: str | None = None


class SqlAlchemyRepository:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        idempotency_lease_seconds: int = 30,
        outbox_max_attempts: int = 10,
        *,
        require_initialized: bool = False,
    ) -> None:
        self.session_factory = session_factory
        self.idempotency_lease_seconds = idempotency_lease_seconds
        self.outbox_max_attempts = outbox_max_attempts
        self._require_initialized = require_initialized
        self._pending_checkpoint: dict[str, Any] | None = None
        self._pending_workflow_run: dict[str, Any] | None = None
        self._audit_session_ids: dict[str, str] = {}
        self._load_or_seed()

    def _load_or_seed(self) -> None:
        with self.session_factory() as session:
            has_seed = session.scalar(select(func.count()).select_from(DepartmentRow)) or 0
        if not has_seed:
            if self._require_initialized:
                raise ValueError("The existing runtime database must already be initialized.")
            self._load_seed_memory()
            self._system = SystemStateRow(
                id=1,
                emergency_stop=False,
                simulator_status="idle",
                event_session_id=f"session-{uuid4().hex}",
                current_sequence_number=0,
                seed_data_version=SEED_VERSION,
                last_successful_startup=datetime.now(UTC),
                startup_was_clean=True,
                recovery_status="none",
                updated_at=datetime.now(UTC),
            )
            self.persist()
        else:
            self.reload()

    def _load_seed_memory(self) -> None:
        seed = build_seed()
        self.departments = {x["id"]: Department.model_validate(x) for x in seed["departments"]}
        self.agents = {x["id"]: Agent.model_validate(x) for x in seed["agents"]}
        self.tasks = {x["id"]: Task.model_validate(x) for x in seed["tasks"]}
        self.approvals = {x["id"]: Approval.model_validate(x) for x in seed["approvals"]}
        self.artifacts = {x["id"]: Artifact.model_validate(x) for x in seed["artifacts"]}
        self.context_assemblies: dict[str, ContextAssembly] = {}
        self.notifications = {
            x["id"]: Notification.model_validate(x) for x in seed["notifications"]
        }
        self.audit = [AuditEvent.model_validate(x) for x in seed["audit"]]
        self._audit_session_ids = {item.id: "seed" for item in self.audit}

    def reload(self) -> None:
        self._pending_checkpoint = None
        self._pending_workflow_run = None
        with self.session_factory() as session:
            self.departments = {
                row.id: Department.model_validate(row.payload)
                for row in session.scalars(select(DepartmentRow))
            }
            self.agents = {
                row.id: Agent.model_validate(row.payload)
                for row in session.scalars(select(AgentRow))
            }
            self.tasks = {
                row.id: Task.model_validate(row.payload) for row in session.scalars(select(TaskRow))
            }
            self.approvals = {
                row.id: Approval.model_validate(row.payload)
                for row in session.scalars(select(ApprovalRow))
            }
            self.artifacts = {
                row.id: Artifact.model_validate(row.payload)
                for row in session.scalars(select(ArtifactRow))
            }
            self.context_assemblies = {
                row.id: ContextAssembly.model_validate(row.payload)
                for row in session.scalars(
                    select(ContextAssemblyRow).order_by(ContextAssemblyRow.created_at)
                )
            }
            self.notifications = {
                row.id: Notification.model_validate(row.payload)
                for row in session.scalars(select(NotificationRow))
            }
            self.audit = [
                self._audit_from_row(row)
                for row in session.scalars(select(AuditEventRow).order_by(AuditEventRow.timestamp))
            ]
            self._audit_session_ids = {
                row.id: row.event_session_id for row in session.scalars(select(AuditEventRow))
            }
            self._system = session.get(SystemStateRow, 1)
            if self._system is None:
                if self._require_initialized:
                    raise ValueError("The existing runtime database is missing its system state.")
                self._system = SystemStateRow(
                    id=1,
                    emergency_stop=False,
                    simulator_status="idle",
                    event_session_id=f"session-{uuid4().hex}",
                    current_sequence_number=0,
                    seed_data_version=SEED_VERSION,
                    startup_was_clean=True,
                    recovery_status="none",
                    updated_at=datetime.now(UTC),
                )
                session.add(self._system)
                session.commit()

    @property
    def emergency_stop(self) -> bool:
        return self._system.emergency_stop

    def refresh_event_cursor(self) -> None:
        """Observe external outbox commits without replacing staged domain state."""
        event_session_id, sequence_number = self.current_event_cursor()
        self._system.event_session_id = event_session_id
        self._system.current_sequence_number = sequence_number

    @emergency_stop.setter
    def emergency_stop(self, value: bool) -> None:
        self._system.emergency_stop = value

    @property
    def event_session_id(self) -> str:
        return self._system.event_session_id

    @property
    def sequence(self) -> int:
        return self._system.current_sequence_number

    def current_event_cursor(self) -> tuple[str, int]:
        """Read the committed simulator-session cursor without mutating state."""

        with self.session_factory() as session:
            state = session.get(SystemStateRow, 1)
            if state is None:
                raise RuntimeError("System state is unavailable.")
            return state.event_session_id, state.current_sequence_number

    def next_sequence(self) -> int:
        """Allocate the pre-reset audit sequence used only by simulator reset.

        Ordinary domain events allocate their cursor atomically with the outbox
        insert in ``enqueue_event``.
        """

        event_session_id, committed_sequence = self.current_event_cursor()
        self._system.event_session_id = event_session_id
        self._system.current_sequence_number = committed_sequence + 1
        return self._system.current_sequence_number

    def reset_sequence(self) -> None:
        self._system.event_session_id = f"session-{uuid4().hex}"
        self._system.current_sequence_number = 0

    @staticmethod
    def require(store: dict[str, object], item_id: str, kind: str) -> object:
        if item_id not in store:
            raise DomainError(f"{kind.upper()}_NOT_FOUND", f"The {kind} was not found.", 404)
        return store[item_id]

    def list_tasks_durable(self) -> list[Task]:
        """Read task state from the shared database instead of process-local cache."""

        with self.session_factory() as session:
            return [
                Task.model_validate(row.payload)
                for row in session.scalars(select(TaskRow).order_by(TaskRow.created_at, TaskRow.id))
            ]

    def get_task_durable(self, task_id: str) -> Task:
        """Read one task from the shared database and preserve public not-found semantics."""

        with self.session_factory() as session:
            row = session.get(TaskRow, task_id)
            if row is None:
                raise DomainError("TASK_NOT_FOUND", "The task was not found.", 404)
            return Task.model_validate(row.payload)

    def list_tasks_page(self, *, offset: int, limit: int) -> list[Task]:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Task pages require bounded offset and limit")
        with self.session_factory() as session:
            rows = session.scalars(
                select(TaskRow).order_by(TaskRow.created_at, TaskRow.id).offset(offset).limit(limit)
            )
            return [Task.model_validate(row.payload) for row in rows]

    def task_audit_page(self, task_id: str, *, offset: int, limit: int) -> list[AuditEvent]:
        if offset < 0 or not 1 <= limit <= 100:
            raise ValueError("Audit pages require bounded offset and limit")
        with self.session_factory() as session:
            rows = session.scalars(
                select(AuditEventRow)
                .where(AuditEventRow.task_id == task_id)
                .order_by(AuditEventRow.timestamp, AuditEventRow.id)
                .offset(offset)
                .limit(limit)
            )
            return [self._audit_from_row(row) for row in rows]

    def system_control_snapshot(self):
        from app.models.remote_control import RemoteSystemStatus

        with self.session_factory() as session:
            row = session.get(SystemStateRow, 1)
            if row is None:
                raise DomainError(
                    "SYSTEM_STATE_UNAVAILABLE", "Durable system state is unavailable.", 503
                )
            return RemoteSystemStatus(
                emergencyStop=row.emergency_stop,
                simulatorStatus=row.simulator_status,
                recoveryStatus=row.recovery_status,
                eventSessionId=row.event_session_id,
                lastSequenceNumber=row.current_sequence_number,
            )

    def record_process_lifecycle(self, *, starting: bool) -> None:
        """Record API lifecycle without flushing cached worker-owned state."""

        now = datetime.now(UTC)
        values = {
            "updated_at": now,
            "startup_was_clean": not starting,
            "last_successful_startup" if starting else "last_clean_shutdown": now,
        }
        with UnitOfWork(self.session_factory) as uow:
            assert uow.session is not None
            uow.session.execute(
                update(SystemStateRow).where(SystemStateRow.id == 1).values(**values)
            )
        for key, value in values.items():
            setattr(self._system, key, value)

    def persist(self) -> None:
        try:
            with UnitOfWork(self.session_factory) as uow:
                assert uow.session is not None
                self._persist_entities(uow.session)
                self._persist_audit(uow.session)
                db_system = uow.session.get(SystemStateRow, 1)
                if db_system:
                    self._system.current_sequence_number = db_system.current_sequence_number
                    self._system.event_session_id = db_system.event_session_id
                self._system.updated_at = datetime.now(UTC)
                uow.session.merge(self._system)
        except Exception:
            self.reload()
            raise

    def _legacy_agent_reference(self, agent_id: str | None) -> str | None:
        # Native identity assignments stay in the task payload. These foreign
        # keys project only the separate simulator agents table.
        return agent_id if agent_id in self.agents else None

    @staticmethod
    def _task_row(item: Task) -> TaskRow:
        return TaskRow(
            id=item.id,
            title=item.title,
            description=item.description,
            original_request=item.request,
            parent_task_id=item.parentTaskId,
            project_id=item.projectId,
            creator=item.createdBy,
            assigned_manager_id=item.assignedManagerId,
            priority=item.priority,
            status=item.status,
            progress=item.progress,
            status_message=item.statusMessage,
            result=item.result,
            error=item.error,
            retry_count=item.retryCount,
            maximum_retries=item.maxRetries,
            schema_version=item.schemaVersion,
            payload=item.model_dump(mode="json"),
            created_at=item.createdAt,
            started_at=item.startedAt,
            updated_at=item.updatedAt,
            completed_at=item.completedAt,
        )

    def _task_row_for_persistence(self, item: Task) -> TaskRow:
        row = self._task_row(item)
        row.assigned_manager_id = self._legacy_agent_reference(item.assignedManagerId)
        return row

    @staticmethod
    def _context_row(item: ContextAssembly) -> ContextAssemblyRow:
        return ContextAssemblyRow(
            id=item.id,
            task_id=item.taskId,
            project_id=item.projectId,
            status=item.status,
            input_hash=item.inputHash,
            request_hash=item.requestHash,
            policy_version=item.policyVersion,
            included_source_count=item.report.includedSourceCount,
            excluded_source_count=item.report.excludedSourceCount,
            redaction_count=item.report.redactionCount,
            injection_finding_count=item.report.injectionFindingCount,
            conflict_count=item.report.conflictCount,
            schema_version=item.schemaVersion,
            payload=item.model_dump(mode="json"),
            created_at=item.createdAt,
        )

    def _persist_entities(self, session: Session) -> None:
        for item in self.departments.values():
            payload = item.model_dump(mode="json")
            session.merge(
                DepartmentRow(
                    id=item.id,
                    name=item.name,
                    description=item.description,
                    manager_agent_id=item.managerAgentId,
                    schema_version="1.0",
                    payload=payload,
                )
            )
        session.flush()
        for item in self.agents.values():
            session.merge(
                AgentRow(
                    id=item.id,
                    name=item.name,
                    role=item.role,
                    description=item.description,
                    department_id=item.departmentId,
                    manager_id=item.managerId,
                    status=item.status,
                    previous_status=item.previousStatus,
                    current_task_id=item.currentTaskId,
                    progress=item.progress,
                    status_message=item.statusMessage,
                    deployment_status=item.deploymentStatus,
                    is_temporary=item.isTemporary,
                    schema_version=item.schemaVersion,
                    version=item.version,
                    payload=item.model_dump(mode="json"),
                    created_at=item.createdAt,
                    updated_at=item.updatedAt,
                )
            )
            session.flush()
        for item in self.tasks.values():
            session.merge(self._task_row_for_persistence(item))
            session.flush()
        for item in self.approvals.values():
            updated = item.reviewedAt or item.createdAt
            session.merge(
                ApprovalRow(
                    id=item.id,
                    task_id=item.taskId,
                    requesting_agent_id=item.requestedByAgentId,
                    action_type=item.actionType,
                    title=item.title,
                    description=item.description,
                    reason=item.reason,
                    risk_level=item.riskLevel,
                    affected_resources=item.affectedResources,
                    exact_action_preview=item.exactActionPreview,
                    expected_outcome=item.expectedOutcome,
                    reversal_method=item.reversalMethod,
                    expires_at=item.expiresAt,
                    status=item.status,
                    reviewed_by=item.reviewedBy,
                    reviewed_at=item.reviewedAt,
                    decision_note=item.decisionNote,
                    schema_version=item.schemaVersion,
                    payload=item.model_dump(mode="json"),
                    created_at=item.createdAt,
                    updated_at=updated,
                )
            )
        for item in self.artifacts.values():
            session.merge(
                ArtifactRow(
                    id=item.id,
                    task_id=item.taskId,
                    producing_agent_id=None,
                    name=item.name,
                    artifact_type=item.type,
                    description=item.summary,
                    content_reference=item.simulatedPath,
                    metadata_json={"simulated": True},
                    version="1.0.0",
                    schema_version="1.0",
                    payload=item.model_dump(mode="json"),
                    created_at=item.createdAt,
                    updated_at=item.createdAt,
                )
            )
        for item in self.context_assemblies.values():
            session.merge(self._context_row(item))
        for item in self.notifications.values():
            session.merge(
                NotificationRow(
                    id=item.id,
                    notification_type=item.level,
                    title=item.title,
                    message=item.message,
                    related_task_id=item.taskId,
                    related_agent_id=None,
                    is_read=item.isRead,
                    metadata_json={},
                    schema_version="1.0",
                    payload=item.model_dump(mode="json"),
                    created_at=item.createdAt,
                    read_at=datetime.now(UTC) if item.isRead else None,
                )
            )
        session.execute(delete(TaskAgentRow))
        session.execute(delete(TaskDependencyRow))
        session.execute(delete(TaskBlockerRow))
        task_ids = set(self.tasks)
        for item in self.tasks.values():
            for agent_id in item.assignedAgentIds:
                if agent_id in self.agents:
                    session.add(TaskAgentRow(task_id=item.id, agent_id=agent_id))
            for dependency in item.dependencies:
                if dependency.taskId in task_ids:
                    session.add(
                        TaskDependencyRow(
                            task_id=item.id,
                            dependency_task_id=dependency.taskId,
                            dependency_type=dependency.type,
                        )
                    )
            for blocker_id in item.blockedBy:
                if blocker_id in task_ids:
                    session.add(TaskBlockerRow(task_id=item.id, blocker_task_id=blocker_id))

    def _persist_audit(self, session: Session) -> None:
        existing = set(session.scalars(select(AuditEventRow.id)))
        for item in self.audit:
            if item.id not in existing:
                verified_actor = (
                    item.payload.get("verifiedActorId") if isinstance(item.payload, dict) else None
                )
                actor = item.actorAgentId or (
                    verified_actor if isinstance(verified_actor, str) else None
                )
                session.add(
                    AuditEventRow(
                        id=item.id,
                        event_type=item.eventType,
                        actor=item.actorIdentityId or actor or "system",
                        agent_id=item.actorAgentId,
                        task_id=item.taskId,
                        approval_id=item.approvalId,
                        previous_state=item.previousState,
                        new_state=item.newState,
                        correlation_id=item.correlationId,
                        sequence_number=item.sequenceNumber,
                        event_session_id=self._audit_session_ids.get(
                            item.id, self.event_session_id
                        ),
                        timestamp=item.timestamp,
                        payload={
                            "summary": item.summary,
                            "payload": item.payload,
                            "artifactIds": item.artifactIds,
                            **(
                                {"actorIdentityId": item.actorIdentityId}
                                if item.actorIdentityId
                                else {}
                            ),
                        },
                        schema_version="1.0",
                    )
                )

    @staticmethod
    def _audit_from_row(row: AuditEventRow) -> AuditEvent:
        payload = row.payload.get("payload", {})
        actor_id = row.agent_id
        if actor_id is None and isinstance(payload, dict):
            verified_actor = payload.get("verifiedActorId")
            actor_id = verified_actor if isinstance(verified_actor, str) else None
        return AuditEvent(
            id=row.id,
            timestamp=row.timestamp,
            eventType=row.event_type,
            actorAgentId=actor_id,
            actorIdentityId=row.payload.get("actorIdentityId"),
            taskId=row.task_id,
            previousState=row.previous_state,
            newState=row.new_state,
            summary=row.payload.get("summary", row.event_type),
            correlationId=row.correlation_id,
            sequenceNumber=row.sequence_number,
            payload=row.payload.get("payload", {}),
            artifactIds=row.payload.get("artifactIds", []),
            approvalId=row.approval_id,
        )

    def add_audit(
        self,
        event_type: str,
        summary: str,
        sequence: int,
        task_id: str | None = None,
        agent_id: str | None = None,
        previous: str | None = None,
        new: str | None = None,
        payload: dict[str, object] | None = None,
    ) -> AuditEvent:
        item = self.stage_audit(
            event_type, summary, sequence, task_id, agent_id, previous, new, payload
        )
        self.persist()
        return item

    def stage_audit(
        self,
        event_type: str,
        summary: str,
        sequence: int,
        task_id: str | None = None,
        agent_id: str | None = None,
        previous: str | None = None,
        new: str | None = None,
        payload: dict[str, object] | None = None,
        event_session_id: str | None = None,
        correlation_id: str = "phase-2-demo",
        actor_identity_id: str | None = None,
    ) -> AuditEvent:
        item = AuditEvent(
            id=f"audit-{uuid4().hex[:12]}",
            timestamp=datetime.now(UTC),
            eventType=event_type,
            actorAgentId=agent_id,
            actorIdentityId=actor_identity_id,
            taskId=task_id,
            previousState=previous,
            newState=new,
            summary=summary,
            correlationId=correlation_id,
            sequenceNumber=sequence,
            payload=payload or {},
            approvalId=str((payload or {}).get("approvalId"))
            if (payload or {}).get("approvalId")
            else None,
        )
        self.audit.append(item)
        if event_session_id:
            self._audit_session_ids[item.id] = event_session_id
        return item

    def complete_idempotency(
        self, result: IdempotencyResult, *, authorize: Callable[[Session], None] | None = None
    ) -> None:
        try:
            with UnitOfWork(self.session_factory) as uow:
                assert uow.session is not None
                if authorize is not None:
                    if uow.session.bind and uow.session.bind.dialect.name == "sqlite":
                        uow.session.execute(text("BEGIN IMMEDIATE"))
                    uow.session.execute(
                        update(SystemStateRow)
                        .where(SystemStateRow.id == 1)
                        .values(updated_at=datetime.now(UTC))
                    )
                    authorize(uow.session)
                self._store_idempotency(uow.session, result)
        except Exception:
            self.reload()
            raise

    def enqueue_event(
        self,
        envelope: dict[str, Any],
        idempotency: IdempotencyResult | None = None,
        *,
        created_task: Task | None = None,
        created_goal: Goal | None = None,
        created_context: tuple[ContextAssembly, Task] | None = None,
        updated_task: Task | None = None,
        authorize: Callable[[Session], None] | None = None,
        domain_effects: Callable[[Session], None] | None = None,
        system_emergency_stop: bool | None = None,
    ) -> dict[str, Any]:
        if system_emergency_stop is not None and authorize is None:
            raise ValueError("System control writes require fenced authorization")
        audit = envelope.pop("_audit", None)
        persist_cache = (
            created_task is None
            and created_context is None
            and updated_task is None
            and system_emergency_stop is None
        )
        pending_checkpoint = (
            self._pending_checkpoint if persist_cache or system_emergency_stop is not None else None
        )
        pending_workflow_run = self._pending_workflow_run if persist_cache else None
        committed_agents = None
        try:
            with UnitOfWork(self.session_factory) as uow:
                assert uow.session is not None
                session = uow.session
                cursor = session.execute(
                    update(SystemStateRow)
                    .where(SystemStateRow.id == 1)
                    .values(
                        current_sequence_number=SystemStateRow.current_sequence_number + 1,
                        updated_at=datetime.now(UTC),
                    )
                    .returning(
                        SystemStateRow.event_session_id,
                        SystemStateRow.current_sequence_number,
                    )
                ).one_or_none()
                if cursor is None:
                    raise RuntimeError("System state is unavailable.")
                if authorize is not None:
                    authorize(session)
                event_session_id, sequence_number = cursor
                envelope.update(
                    {
                        "eventSessionId": event_session_id,
                        "sequenceNumber": sequence_number,
                    }
                )
                self._system.event_session_id = event_session_id
                self._system.current_sequence_number = sequence_number
                if isinstance(audit, dict):
                    self.stage_audit(
                        str(envelope["eventType"]),
                        str(audit["summary"]),
                        sequence_number,
                        str(envelope["taskId"]) if envelope.get("taskId") else None,
                        str(envelope["agentId"]) if envelope.get("agentId") else None,
                        str(audit["previous"]) if audit.get("previous") is not None else None,
                        str(audit["new"]) if audit.get("new") is not None else None,
                        audit.get("payload") if isinstance(audit.get("payload"), dict) else None,
                        event_session_id=event_session_id,
                        correlation_id=str(envelope["correlationId"]),
                        actor_identity_id=audit.get("actorIdentityId"),
                    )
                if persist_cache:
                    self._persist_entities(session)
                    db_system = session.get(SystemStateRow, 1)
                    if db_system:
                        self._system.current_sequence_number = db_system.current_sequence_number
                        self._system.event_session_id = db_system.event_session_id
                    self._system.updated_at = datetime.now(UTC)
                    session.merge(self._system)
                elif system_emergency_stop is not None:
                    session.execute(
                        update(SystemStateRow)
                        .where(SystemStateRow.id == 1)
                        .values(emergency_stop=system_emergency_stop)
                    )
                    committed_agents = self._persist_system_agent_control(
                        session, system_emergency_stop
                    )
                    if pending_checkpoint is not None:
                        payload = pending_checkpoint["payload"]
                        payload["agentStatuses"] = {
                            key: agent.status for key, agent in committed_agents.items()
                        }
                        payload["agentLocations"] = {
                            key: agent.office.currentDestination
                            for key, agent in committed_agents.items()
                        }
                        tasks = list(session.scalars(select(TaskRow)))
                        payload["taskStatuses"] = {task.id: task.status for task in tasks}
                        payload["taskProgressValues"] = {task.id: task.progress for task in tasks}
                elif created_task is not None:
                    # The sequence update above serializes this write with worker
                    # commits. Never flush the API's stale task/agent cache here.
                    self._insert_created_task(session, created_task)
                    if created_goal is not None:
                        persist_goal(session, created_goal)
                elif created_context is not None:
                    self._persist_created_context(session, *created_context)
                elif updated_task is not None:
                    session.merge(self._task_row_for_persistence(updated_task))
                    session.execute(
                        delete(TaskAgentRow).where(TaskAgentRow.task_id == updated_task.id)
                    )
                    for agent_id in updated_task.assignedAgentIds:
                        if agent_id in self.agents:
                            session.add(TaskAgentRow(task_id=updated_task.id, agent_id=agent_id))
                    session.flush()
                self._persist_audit(session)
                if pending_workflow_run:
                    session.add(WorkflowRunRow(**pending_workflow_run))
                    session.flush()
                session.add(
                    OutboxEventRow(
                        id=envelope["eventId"],
                        event_type=envelope["eventType"],
                        envelope=envelope,
                        correlation_id=envelope["correlationId"],
                        event_session_id=self.event_session_id,
                        sequence_number=envelope["sequenceNumber"],
                        status="pending",
                        created_at=datetime.now(UTC),
                        publish_attempt_count=0,
                    )
                )
                if pending_checkpoint:
                    self._write_checkpoint(session, pending_checkpoint)
                if domain_effects is not None:
                    domain_effects(session)
                if idempotency:
                    self._store_idempotency(session, idempotency)
        except Exception:
            self.reload()
            raise
        if pending_workflow_run:
            self._pending_workflow_run = None
        if committed_agents is not None:
            self.agents = committed_agents
        if pending_checkpoint:
            self._system.last_checkpoint_id = pending_checkpoint["id"]
            self._system.simulator_status = pending_checkpoint["status"]
            self._pending_checkpoint = None
        if created_task is not None:
            self.tasks[created_task.id] = created_task
        if created_context is not None:
            self.context_assemblies[created_context[0].id] = created_context[0]
        return envelope

    @staticmethod
    def _persist_system_agent_control(session: Session, stop: bool) -> dict[str, Agent]:
        """Read current agent projections under the control-plane write fence.

        Update only the control fields. Task/lease state and other stale API
        projections never enter this system-control commit.
        """
        agents = {}
        for row in session.scalars(select(AgentRow)):
            agent = Agent.model_validate(row.payload)
            changed = False
            if stop and agent.status in ACTIVE_STATES:
                agent.previousStatus = agent.status
                agent.status = "paused"
                agent.statusMessage = "Paused by emergency stop"
                changed = True
            elif not stop and agent.status == "paused" and agent.previousStatus:
                agent.status = agent.previousStatus
                agent.previousStatus = None
                agent.statusMessage = "Resumed after emergency stop"
                changed = True
            if changed:
                row.status = agent.status
                row.previous_status = agent.previousStatus
                row.status_message = agent.statusMessage
                row.payload = agent.model_dump(mode="json")
                row.updated_at = datetime.now(UTC)
            agents[row.id] = agent
        return agents

    def _persist_created_context(self, session: Session, item: ContextAssembly, task: Task) -> None:
        row = session.get(TaskRow, task.id, with_for_update=True)
        if row is None:
            raise DomainError("TASK_NOT_FOUND", "The task was not found.", 404)
        current = Task.model_validate(row.payload)
        if (current.projectId, current.request) != (task.projectId, task.request):
            raise DomainError(
                "CONTEXT_TASK_CHANGED",
                "The task input changed while preparing context. Try again.",
                409,
            )
        session.merge(self._context_row(item))
        if task.teamSelection is not None:
            if (
                current.teamSelection
                and current.teamSelection.status == "completed"
                and current.teamSelection.selectionId != task.teamSelection.selectionId
            ):
                raise DomainError(
                    "CONTEXT_TEAM_CHANGED",
                    "Team selection changed while preparing context. Try again.",
                    409,
                )
            current.teamSelection = task.teamSelection
            current.assignedManagerId = task.assignedManagerId
            current.assignedAgentIds = task.assignedAgentIds
            row.payload = current.model_dump(mode="json")
            row.assigned_manager_id = self._legacy_agent_reference(current.assignedManagerId)
            session.execute(delete(TaskAgentRow).where(TaskAgentRow.task_id == task.id))
            for agent_id in current.assignedAgentIds:
                # Match _persist_entities: task_agents is the legacy simulator
                # projection, while task.teamSelection owns real identity IDs.
                if agent_id in self.agents:
                    session.add(TaskAgentRow(task_id=task.id, agent_id=agent_id))
        session.flush()

    def _insert_created_task(self, session: Session, item: Task) -> None:
        if item.correctionOfTaskId is not None:
            source_row = session.get(TaskRow, item.correctionOfTaskId, with_for_update=True)
            if source_row is None:
                raise DomainError(
                    "TASK_NOT_FOUND", "The correction source task was not found.", 404
                )
            source = Task.model_validate(source_row.payload)
            validate_correction_source(source)
            if source.projectId != item.projectId:
                raise DomainError(
                    "TASK_CORRECTION_SOURCE_CHANGED",
                    "The source project changed while preparing the correction. Try again.",
                    409,
                )
        session.add(self._task_row_for_persistence(item))
        session.flush()

    def pending_outbox(self) -> list[dict[str, Any]]:
        return [envelope for _, envelope in self.pending_outbox_records()]

    def pending_outbox_records(self) -> list[tuple[str, dict[str, Any]]]:
        """Return dispatchable outbox rows in deterministic, session-safe order.

        Runtime events are multiplexed by independent event-session IDs. For each
        runtime session only the lowest unpublished sequence is eligible; an
        exhausted lower sequence keeps that session blocked. Non-runtime events
        preserve the existing retryable-row behavior and are not blocked by the
        runtime head-of-line rules.
        """
        with self.session_factory() as session:
            rows = list(
                session.scalars(
                    select(OutboxEventRow)
                    .where(OutboxEventRow.status.in_(["pending", "failed"]))
                    .order_by(
                        OutboxEventRow.event_session_id,
                        OutboxEventRow.sequence_number,
                        OutboxEventRow.created_at,
                        OutboxEventRow.id,
                    )
                )
            )
        eligible: list[OutboxEventRow] = []
        runtime_by_session: dict[str, list[OutboxEventRow]] = {}
        for row in rows:
            retryable = row.publish_attempt_count < self.outbox_max_attempts
            if not row.event_type.startswith("agent_runtime."):
                if retryable:
                    eligible.append(row)
                continue
            runtime_by_session.setdefault(row.event_session_id or "legacy", []).append(row)
        for session_rows in runtime_by_session.values():
            head = min(
                session_rows,
                key=lambda row: (
                    row.sequence_number,
                    row.created_at,
                    row.id,
                ),
            )
            if head.publish_attempt_count < self.outbox_max_attempts:
                eligible.append(head)
        eligible.sort(
            key=lambda row: (
                row.created_at,
                row.event_session_id or "legacy",
                row.sequence_number,
                row.id,
            )
        )
        return [(row.id, row.envelope) for row in eligible]

    def exhausted_outbox_sessions(self) -> set[str]:
        with self.session_factory() as session:
            return {
                row.event_session_id or "legacy"
                for row in session.scalars(
                    select(OutboxEventRow).where(
                        OutboxEventRow.status == "failed",
                        OutboxEventRow.publish_attempt_count >= self.outbox_max_attempts,
                        OutboxEventRow.event_type.like("agent_runtime.%"),
                    )
                )
            }

    def mark_outbox(self, event_id: str, published: bool, error: str | None = None) -> None:
        with self.session_factory() as session, session.begin():
            session.execute(
                update(OutboxEventRow)
                .where(
                    OutboxEventRow.id == event_id,
                    OutboxEventRow.status.in_(("pending", "failed")),
                    OutboxEventRow.publish_attempt_count < self.outbox_max_attempts,
                )
                .values(
                    publish_attempt_count=OutboxEventRow.publish_attempt_count + 1,
                    status="published" if published else "failed",
                    published_at=datetime.now(UTC) if published else None,
                    last_publish_error=error,
                )
            )

    def outbox_publishable(self, event_id: str) -> bool:
        with self.session_factory() as session:
            row = session.get(OutboxEventRow, event_id)
            return (
                row is not None
                and row.status in {"pending", "failed"}
                and row.publish_attempt_count < self.outbox_max_attempts
            )

    def outbox_pending_count(self) -> int:
        with self.session_factory() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(OutboxEventRow)
                    .where(OutboxEventRow.status != "published")
                )
                or 0
            )

    def outbox_exhausted_count(self) -> int:
        with self.session_factory() as session:
            return int(
                session.scalar(
                    select(func.count())
                    .select_from(OutboxEventRow)
                    .where(
                        OutboxEventRow.status == "failed",
                        OutboxEventRow.publish_attempt_count >= self.outbox_max_attempts,
                    )
                )
                or 0
            )

    def context_assembler_status(self) -> ContextAssemblerStatus:
        assemblies = list(self.context_assemblies.values())
        return ContextAssemblerStatus(
            totalAssemblies=len(assemblies),
            completedAssemblies=sum(item.status == "completed" for item in assemblies),
            reviewRequiredAssemblies=sum(item.status == "review_required" for item in assemblies),
            includedSources=sum(item.report.includedSourceCount for item in assemblies),
            excludedSources=sum(item.report.excludedSourceCount for item in assemblies),
            redactions=sum(item.report.redactionCount for item in assemblies),
            injectionFindings=sum(item.report.injectionFindingCount for item in assemblies),
            lastAssemblyAt=max(
                (item.createdAt for item in assemblies),
                default=None,
            ),
        )

    @staticmethod
    def request_hash(payload: Any) -> str:
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        return sha256(canonical.encode()).hexdigest()

    def idempotency_lookup(
        self, key: str, command: str, payload: Any
    ) -> tuple[int, dict[str, Any]] | None:
        digest = self.request_hash(payload)
        with self.session_factory() as session:
            row = session.scalar(
                select(IdempotencyRecordRow).where(
                    IdempotencyRecordRow.idempotency_key == key,
                    IdempotencyRecordRow.command_type == command,
                )
            )
            if not row:
                return None
            if row.canonical_request_hash != digest:
                raise DomainError(
                    "IDEMPOTENCY_KEY_CONFLICT",
                    "The idempotency key was already used with a different request.",
                    409,
                )
            if row.response_status == 0:
                raise DomainError(
                    "IDEMPOTENCY_REQUEST_IN_PROGRESS",
                    "A command with this idempotency key is still in progress.",
                    409,
                )
            return row.response_status, row.response_body

    def idempotency_claim(self, key: str, command: str, payload: Any) -> IdempotencyClaim:
        digest = self.request_hash(payload)
        now = datetime.now(UTC)
        lease_expires_at = now + timedelta(seconds=self.idempotency_lease_seconds)
        try:
            with self.session_factory() as session, session.begin():
                row = session.scalar(
                    select(IdempotencyRecordRow).where(
                        IdempotencyRecordRow.idempotency_key == key,
                        IdempotencyRecordRow.command_type == command,
                    )
                )
                if row:
                    if row.canonical_request_hash != digest:
                        raise DomainError(
                            "IDEMPOTENCY_KEY_CONFLICT",
                            "The idempotency key was already used with a different request.",
                            409,
                        )
                    if row.response_status != 0:
                        return IdempotencyClaim(
                            response=(row.response_status, row.response_body), owned=False
                        )
                    reclaimed = session.execute(
                        update(IdempotencyRecordRow)
                        .where(
                            IdempotencyRecordRow.id == row.id,
                            IdempotencyRecordRow.response_status == 0,
                            or_(
                                IdempotencyRecordRow.expiration_at.is_(None),
                                IdempotencyRecordRow.expiration_at <= now,
                            ),
                        )
                        .values(
                            created_at=now,
                            expiration_at=lease_expires_at,
                            response_body={},
                            created_resource_id=None,
                        )
                        .execution_options(synchronize_session=False)
                    )
                    if reclaimed.rowcount == 1:
                        return IdempotencyClaim(
                            response=None,
                            owned=True,
                            lease_expires_at=lease_expires_at,
                        )
                    raise DomainError(
                        "IDEMPOTENCY_REQUEST_IN_PROGRESS",
                        "A command with this idempotency key is still in progress.",
                        409,
                    )
                session.add(
                    IdempotencyRecordRow(
                        idempotency_key=key,
                        command_type=command,
                        canonical_request_hash=digest,
                        response_status=0,
                        response_body={},
                        created_resource_id=None,
                        created_at=now,
                        expiration_at=lease_expires_at,
                    )
                )
        except IntegrityError:
            return self.idempotency_claim(key, command, payload)
        return IdempotencyClaim(response=None, owned=True, lease_expires_at=lease_expires_at)

    @staticmethod
    def _store_idempotency(session: Session, result: IdempotencyResult) -> None:
        completed = session.execute(
            update(IdempotencyRecordRow)
            .where(
                IdempotencyRecordRow.idempotency_key == result.key,
                IdempotencyRecordRow.command_type == result.command,
                IdempotencyRecordRow.response_status == 0,
                IdempotencyRecordRow.expiration_at == result.lease_expires_at,
            )
            .values(
                response_status=result.status,
                response_body=result.body,
                created_resource_id=result.resource_id,
                expiration_at=None,
            )
            .execution_options(synchronize_session=False)
        )
        if completed.rowcount != 1:
            raise RuntimeError("The idempotency claim lease was lost before command commit.")

    def idempotency_abandon(self, key: str, command: str, lease_expires_at: datetime) -> None:
        with self.session_factory() as session, session.begin():
            session.execute(
                delete(IdempotencyRecordRow).where(
                    IdempotencyRecordRow.idempotency_key == key,
                    IdempotencyRecordRow.command_type == command,
                    IdempotencyRecordRow.response_status == 0,
                    IdempotencyRecordRow.expiration_at == lease_expires_at,
                )
            )

    def create_workflow_run(self, run_id: str, total_steps: int) -> None:
        now = datetime.now(UTC)
        self._pending_workflow_run = {
            "id": run_id,
            "correlation_id": run_id,
            "root_task_id": "task-demo",
            "workflow_type": "deterministic-demo",
            "workflow_version": "2.0",
            "current_step_index": 0,
            "current_step_identifier": None,
            "status": "running",
            "started_at": now,
            "updated_at": now,
            "retry_count": 0,
            "resume_eligibility": True,
        }
        self._system.last_workflow_run_id = run_id
        self._system.simulator_status = "running"
        self._system.recovery_status = "none"

    def active_workflow(self) -> WorkflowRunRow | None:
        with self.session_factory() as session:
            return session.scalar(
                select(WorkflowRunRow)
                .where(
                    WorkflowRunRow.status.in_(
                        ["running", "paused", "recovery_required", "waiting_for_approval"]
                    )
                )
                .order_by(WorkflowRunRow.started_at.desc())
            )

    def health_probe(self, expected_revision: str) -> tuple[bool, bool]:
        try:
            with self.session_factory() as session:
                session.execute(text("SELECT 1"))
        except SQLAlchemyError:
            return False, False
        try:
            with self.session_factory() as session:
                revision = session.scalar(text("SELECT version_num FROM alembic_version"))
        except SQLAlchemyError:
            return True, False
        return True, revision == expected_revision

    def checkpoint(
        self,
        run_id: str,
        step_index: int,
        step_identifier: str,
        simulator_variables: dict[str, Any] | None = None,
        status: str = "running",
    ) -> str:
        checkpoint = self._build_checkpoint(
            run_id, step_index, step_identifier, simulator_variables, status
        )
        with self.session_factory() as session, session.begin():
            self._write_checkpoint(session, checkpoint)
        self._system.last_checkpoint_id = checkpoint["id"]
        self._system.simulator_status = status
        return str(checkpoint["id"])

    def stage_checkpoint(
        self,
        run_id: str,
        step_index: int,
        step_identifier: str,
        simulator_variables: dict[str, Any] | None = None,
        status: str = "running",
    ) -> str:
        checkpoint = self._build_checkpoint(
            run_id, step_index, step_identifier, simulator_variables, status
        )
        checkpoint["payload"]["lastCommittedSequenceNumber"] = self.sequence + 1
        self._pending_checkpoint = checkpoint
        return str(checkpoint["id"])

    def _build_checkpoint(
        self,
        run_id: str,
        step_index: int,
        step_identifier: str,
        simulator_variables: dict[str, Any] | None,
        status: str,
    ) -> dict[str, Any]:
        checkpoint_id = f"checkpoint-{uuid4().hex}"
        payload = {
            "workflowVersion": "2.0",
            "stepIndex": step_index,
            "stepIdentifier": step_identifier,
            "rootTaskId": "task-demo",
            "agentStatuses": {key: value.status for key, value in self.agents.items()},
            "agentLocations": {
                key: value.office.currentDestination for key, value in self.agents.items()
            },
            "taskStatuses": {key: value.status for key, value in self.tasks.items()},
            "taskProgressValues": {key: value.progress for key, value in self.tasks.items()},
            "pendingApprovals": [
                key for key, value in self.approvals.items() if value.status == "pending"
            ],
            "revisionCount": int((simulator_variables or {}).get("revisionCount", 0)),
            "retryCount": int((simulator_variables or {}).get("retryCount", 0)),
            "emergencyStop": self.emergency_stop,
            "eventSessionId": self.event_session_id,
            "lastCommittedSequenceNumber": self.sequence,
            "simulatorVariables": simulator_variables or {},
        }
        self.validate_checkpoint(payload)
        return {
            "id": checkpoint_id,
            "run_id": run_id,
            "step_index": step_index,
            "step_identifier": step_identifier,
            "payload": payload,
            "status": status,
            "created_at": datetime.now(UTC),
        }

    @staticmethod
    def _write_checkpoint(session: Session, checkpoint: dict[str, Any]) -> None:
        session.add(
            WorkflowCheckpointRow(
                id=checkpoint["id"],
                workflow_run_id=checkpoint["run_id"],
                workflow_version="2.0",
                step_index=checkpoint["step_index"],
                step_identifier=checkpoint["step_identifier"],
                root_task_id="task-demo",
                payload=checkpoint["payload"],
                created_at=checkpoint["created_at"],
            )
        )
        run = session.get(WorkflowRunRow, checkpoint["run_id"])
        if run:
            run.current_step_index = checkpoint["step_index"]
            run.current_step_identifier = checkpoint["step_identifier"]
            run.checkpoint_id = checkpoint["id"]
            run.status = checkpoint["status"]
            run.updated_at = checkpoint["created_at"]
            if checkpoint["status"] in {"completed", "failed"}:
                run.completed_at = checkpoint["created_at"]
                run.resume_eligibility = False
            if checkpoint["status"] == "failed":
                scenario = checkpoint["payload"].get("simulatorVariables", {}).get("scenario")
                run.failure_reason = str(scenario or "Controlled simulated failure.")
        state = session.get(SystemStateRow, 1)
        state.last_checkpoint_id = checkpoint["id"]
        state.simulator_status = checkpoint["status"]
        if checkpoint["status"] == "failed":
            state.recovery_status = "none"

    def load_checkpoint(self, checkpoint_id: str) -> dict[str, Any]:
        with self.session_factory() as session:
            row = session.get(WorkflowCheckpointRow, checkpoint_id)
            if not row:
                raise DomainError(
                    "CHECKPOINT_NOT_FOUND", "The workflow checkpoint was not found.", 404
                )
            payload = row.payload
        self.validate_checkpoint(payload)
        return payload

    def set_workflow_status(self, run_id: str, status: str, reason: str | None = None) -> None:
        with self.session_factory() as session, session.begin():
            run = session.get(WorkflowRunRow, run_id)
            if run:
                run.status = status
                run.updated_at = datetime.now(UTC)
                if status == "cancelled":
                    run.completed_at = datetime.now(UTC)
                if reason:
                    run.pause_reason = reason
            state = session.get(SystemStateRow, 1)
            state.simulator_status = status
            if status in {"running", "completed", "cancelled"}:
                state.recovery_status = "none"
        self._system.simulator_status = status
        if status in {"running", "completed", "cancelled"}:
            self._system.recovery_status = "none"

    @staticmethod
    def validate_checkpoint(payload: dict[str, Any]) -> None:
        required = {
            "workflowVersion",
            "stepIndex",
            "stepIdentifier",
            "rootTaskId",
            "agentStatuses",
            "taskStatuses",
            "eventSessionId",
            "lastCommittedSequenceNumber",
        }
        if (
            not required.issubset(payload)
            or payload["workflowVersion"] != "2.0"
            or not isinstance(payload["stepIndex"], int)
        ):
            raise DomainError(
                "INVALID_CHECKPOINT", "The workflow checkpoint is invalid or incompatible.", 409
            )

    def mark_interrupted_workflow(self) -> str | None:
        with self.session_factory() as session, session.begin():
            run = session.scalar(
                select(WorkflowRunRow)
                .where(WorkflowRunRow.status.in_(["running", "paused", "recovery_required"]))
                .order_by(WorkflowRunRow.started_at.desc())
            )
            if not run:
                return None
            was_paused = run.status == "paused"
            if run.status == "running":
                run.status = "recovery_required"
                run.pause_reason = "Backend restarted before a clean workflow completion."
            run.updated_at = datetime.now(UTC)
            state = session.get(SystemStateRow, 1)
            state.recovery_status = "none" if was_paused else "required"
            state.simulator_status = "paused"
        self._system.recovery_status = "none" if was_paused else "required"
        self._system.simulator_status = "paused"
        return "paused" if was_paused else "recovery_required"

    def reset(
        self,
        run_id: str | None = None,
        idempotency: IdempotencyResult | None = None,
    ) -> None:
        user_tasks = {
            key: value
            for key, value in self.tasks.items()
            if key not in {x["id"] for x in build_seed()["tasks"]}
            and not key.startswith("task-demo-")
        }
        historical_audit = list(self.audit)
        historical_audit_sessions = dict(self._audit_session_ids)
        historical_context_assemblies = {
            key: value
            for key, value in self.context_assemblies.items()
            if not value.taskId.startswith("task-demo-")
        }
        seed = build_seed()
        seed_artifact_ids = {item["id"] for item in seed["artifacts"]}
        seed_notification_ids = {item["id"] for item in seed["notifications"]}
        self._load_seed_memory()
        self.tasks.update(user_tasks)
        self.context_assemblies = historical_context_assemblies
        self.audit = historical_audit
        self._audit_session_ids = historical_audit_sessions
        self.reset_sequence()
        self.emergency_stop = False
        self._system.recovery_status = "none"
        self._system.simulator_status = "idle"
        try:
            with UnitOfWork(self.session_factory) as uow:
                assert uow.session is not None
                session = uow.session
                from app.routine_deployment import admission_closed

                if session.bind and session.bind.dialect.name == "sqlite":
                    session.execute(text("BEGIN IMMEDIATE"))
                session.get(SystemStateRow, 1, with_for_update=True)
                if admission_closed(session):
                    raise DomainError(
                        "ROUTINE_MAINTENANCE_ACTIVE",
                        "A service maintenance window is active.",
                        409,
                    )
                session.execute(delete(TaskAgentRow))
                session.execute(delete(TaskDependencyRow))
                session.execute(delete(TaskBlockerRow))
                session.execute(
                    delete(ContextAssemblyRow).where(ContextAssemblyRow.task_id.like("task-demo-%"))
                )
                demo_lease_tokens = list(
                    session.scalars(
                        select(TaskLeaseRow.lease_token).where(
                            or_(
                                TaskLeaseRow.task_id == "task-demo",
                                TaskLeaseRow.task_id.like("task-demo-%"),
                            )
                        )
                    )
                )
                if demo_lease_tokens:
                    now = datetime.now(UTC)
                    session.execute(
                        update(TaskAttemptRow)
                        .where(TaskAttemptRow.lease_token.in_(demo_lease_tokens))
                        .values(ended_at=now, outcome="simulator_reset")
                    )
                    session.execute(
                        delete(TaskLeaseRow).where(TaskLeaseRow.lease_token.in_(demo_lease_tokens))
                    )
                session.execute(delete(ArtifactRow).where(ArtifactRow.id.not_in(seed_artifact_ids)))
                session.execute(delete(TaskRow).where(TaskRow.id.like("task-demo-%")))
                session.execute(delete(AgentRow).where(AgentRow.is_temporary.is_(True)))
                session.execute(
                    delete(NotificationRow).where(NotificationRow.id.not_in(seed_notification_ids))
                )
                if run_id:
                    run = session.get(WorkflowRunRow, run_id)
                    if run:
                        now = datetime.now(UTC)
                        run.status = "cancelled"
                        run.updated_at = now
                        run.completed_at = now
                        run.pause_reason = "Reset by local operator"
                        run.resume_eligibility = False
                self._persist_entities(session)
                self._persist_audit(session)
                # Reset owns the session transition: commit the newly staged
                # cursor together with its audit and idempotency result.
                # Refreshing from the database here would restore the old session.
                self._system.updated_at = datetime.now(UTC)
                session.merge(self._system)
                if idempotency:
                    self._store_idempotency(session, idempotency)
        except Exception:
            self.reload()
            raise

    def snapshot(self) -> dict[str, object]:
        tasks = self.list_tasks_durable()
        return deepcopy(
            {
                "departments": list(self.departments.values()),
                "agents": list(self.agents.values()),
                "tasks": tasks,
                "approvals": list(self.approvals.values()),
                "artifacts": list(self.artifacts.values()),
                "notifications": list(self.notifications.values()),
                "auditEvents": self.audit,
                "emergencyStop": self.emergency_stop,
            }
        )

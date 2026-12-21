"""Arbitrate admitted source scope using the existing native transaction and rows."""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.core.errors import DomainError
from app.db.models import DevelopmentWorkspaceRow, TaskRow
from app.development_agent.context import refuse
from app.development_agent.repository import DevelopmentAdmissionRow
from app.models.development_capacity import DevelopmentCapacityStatus
from app.models.development_dispatch import DevelopmentAdmission
from app.self_build.policy import digest
from app.self_improvement.backlog_repository import active_task_scope
from app.self_improvement.draft_capacity import settled_review_draft


def overlapping_paths(left, right):
    # Source selections are normalized native paths. Case folding conservatively
    # preserves Windows ownership when a controller inspects records on Linux.
    left, right = left.casefold(), right.casefold()
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def validated_active_admissions(session):
    """Share bounded native ownership validation between admission and observation."""
    rows = session.execute(
        select(DevelopmentAdmissionRow, TaskRow.id)
        .outerjoin(TaskRow, TaskRow.id == DevelopmentAdmissionRow.task_id)
        .where(
            active_task_scope() | TaskRow.id.is_(None),
        )
        .limit(513)
    ).all()
    if len(rows) > 512:
        refuse("DEVELOPMENT_COORDINATION_LIMIT")
    validated = []
    for stored, task_id in rows:
        # Validate first: an untrusted JSON join must never make a corrupt
        # reservation disappear from the conflict set.
        try:
            admission = DevelopmentAdmission.model_validate(stored.payload)
        except ValueError:
            refuse("DEVELOPMENT_COORDINATION_INVALID")
        other = admission.plan
        owner = session.get(DevelopmentWorkspaceRow, other.workspace_id)
        if (
            digest(stored.payload) != stored.integrity_digest
            or other.task_id != task_id
            or owner is None
            or owner.task_id != task_id
            or other.workspace_id != owner.id
            or other.plan_hash != digest(other.model_dump(mode="json", exclude={"plan_hash"}))
        ):
            refuse("DEVELOPMENT_COORDINATION_INVALID")
        validated.append((other, owner))
    return validated


def execution_capacity(session, rows, review_pending_limit):
    parked = (
        sum(settled_review_draft(session, session.get(TaskRow, owner.task_id)) for _, owner in rows)
        if review_pending_limit
        else 0
    )
    return len(rows) - parked, parked


def development_capacity_status(sessions, maximum_active_tasks, *, review_pending_limit=0):
    unavailable = DevelopmentCapacityStatus(maximumActiveTasks=maximum_active_tasks)
    try:
        with sessions() as session:
            count, parked = execution_capacity(
                session, validated_active_admissions(session), review_pending_limit
            )
        return DevelopmentCapacityStatus(
            maximumActiveTasks=maximum_active_tasks,
            admittedTasks=count,
            status="waiting"
            if (
                count >= maximum_active_tasks
                or (review_pending_limit and parked >= review_pending_limit)
            )
            else "available",
            observedAt=datetime.now(UTC),
        )
    except (DomainError, SQLAlchemyError, ValueError, TypeError):
        return unavailable


def require_independent_scope(
    session, workspace, plan, *, maximum_active_tasks=1, review_pending_limit=0
):
    if type(maximum_active_tasks) is not int or not 1 <= maximum_active_tasks <= 4:
        refuse("DEVELOPMENT_TASK_CAPACITY_INVALID")
    rows = validated_active_admissions(session)
    already_admitted = False
    for other, owner in rows:
        task_id = other.task_id
        if task_id == plan.task_id:
            # An existing task owns its durable slot even after the operator
            # lowers the ceiling. Replay/correction still uses original authority.
            already_admitted = True
            continue
        if owner.repository_identity != workspace.repository_identity:
            continue
        if any(
            overlapping_paths(left, right)
            for left in plan.selection.paths
            for right in other.selection.paths
        ):
            refuse("DEVELOPMENT_SOURCE_SCOPE_BUSY")
        if (
            plan.improvement_evidence
            and other.improvement_evidence
            and plan.improvement_evidence.proposal.target_subsystem.casefold()
            == other.improvement_evidence.proposal.target_subsystem.casefold()
        ):
            refuse("DEVELOPMENT_SUBSYSTEM_BUSY")

    # Count globally, including other repositories. All records above were
    # validated first; malformed ownership cannot hide behind a capacity refusal.
    # This is advisory in preview and runs under BEGIN IMMEDIATE in admit().
    if not already_admitted:
        count, parked = execution_capacity(session, rows, review_pending_limit)
        if review_pending_limit and parked >= review_pending_limit:
            refuse("DEVELOPMENT_REVIEW_CAPACITY_BUSY")
        if count >= maximum_active_tasks:
            refuse("DEVELOPMENT_TASK_CAPACITY_BUSY")

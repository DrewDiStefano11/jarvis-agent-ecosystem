"""Arbitrate admitted source scope using the existing native transaction and rows."""

from sqlalchemy import select

from app.db.models import DevelopmentWorkspaceRow, TaskRow
from app.development_agent.context import refuse
from app.development_agent.repository import DevelopmentAdmissionRow
from app.models.development_dispatch import DevelopmentAdmission
from app.self_build.policy import digest
from app.self_improvement.backlog_repository import active_task_scope


def overlapping_paths(left, right):
    # Source selections are normalized native paths. Case folding conservatively
    # preserves Windows ownership when a controller inspects records on Linux.
    left, right = left.casefold(), right.casefold()
    return left == right or left.startswith(right + "/") or right.startswith(left + "/")


def require_independent_scope(session, workspace, plan):
    rows = session.execute(
        select(DevelopmentAdmissionRow, TaskRow.id)
        .outerjoin(TaskRow, TaskRow.id == DevelopmentAdmissionRow.task_id)
        .where(
            DevelopmentAdmissionRow.task_id != plan.task_id,
            active_task_scope() | TaskRow.id.is_(None),
        )
        .limit(513)
    ).all()
    if len(rows) > 512:
        refuse("DEVELOPMENT_COORDINATION_LIMIT")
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

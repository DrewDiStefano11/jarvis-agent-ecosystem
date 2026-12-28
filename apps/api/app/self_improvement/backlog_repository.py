"""Append-only admission provenance linked to the native task lifecycle."""

from hashlib import sha256

from sqlalchemy import and_, exists, literal, or_, select
from sqlalchemy.orm import aliased

from app.core.errors import DomainError
from app.db.models import (
    AuditEventRow,
    ModelExecutionRow,
    ResultArtifactContentRow,
    ResultReviewRow,
    SystemStateRow,
    TaskDependencyRow,
    TaskRow,
)
from app.models.improvement_backlog import (
    ImprovementBacklogEntry,
    ImprovementBacklogItem,
    ImprovementDevelopmentEvidence,
    ReviewedImprovementPlan,
)
from app.models.self_improvement import Analysis
from app.self_improvement.backlog_selection import SELECTABLE, material_evidence, scope_key
from app.self_improvement.draft_capacity import settled_review_draft
from app.self_improvement.engine import digest
from app.self_improvement.repository import ImprovementRecordRow

ENTRY_KIND = "backlog_entry"
TERMINAL_TASKS = ("completed", "cancelled", "failed")
MAX_ACTIVE_BACKLOG = 512
MAX_EXHAUSTED_HISTORY = 512


def active_task_scope(task=TaskRow):
    """Operator-retryable failures still reserve their original work scope."""
    return or_(
        task.status.not_in(TERMINAL_TASKS),
        and_(task.status == "failed", task.retry_count < task.maximum_retries),
    )


def _reviewed_successors(successor, parent_id=TaskRow.id):
    return (
        select(successor.id)
        .join(
            ResultReviewRow,
            ResultReviewRow.payload["developmentTaskId"].as_string() == successor.id,
        )
        .join(ModelExecutionRow, ModelExecutionRow.execution_id == ResultReviewRow.execution_id)
        .where(
            successor.parent_task_id == parent_id,
            ModelExecutionRow.task_id == parent_id,
            ResultReviewRow.decision == "accept",
        )
        .correlate(TaskRow)
    )


def _exhausted_task(task):
    # An operator can cancel a failed task after the native attempt was exhausted.
    terminal_failure = exists(
        select(AuditEventRow.id)
        .where(
            AuditEventRow.task_id == task.id,
            AuditEventRow.new_state == "failed",
            AuditEventRow.event_type.in_(("task.failed", "task.lease.expired")),
            AuditEventRow.payload["payload"]["attemptNumber"].as_integer() >= task.maximum_retries,
        )
        .correlate(task)
    )
    return and_(
        task.retry_count >= task.maximum_retries,
        or_(task.status == "failed", and_(task.status == "cancelled", terminal_failure)),
    )


def _reviewed_delivery(task):
    receipt = AuditEventRow.payload["payload"]["receipt"]
    return exists(
        select(AuditEventRow.id)
        .where(
            AuditEventRow.task_id == task.id,
            AuditEventRow.event_type == "publication.result_reviewed",
            AuditEventRow.new_state == task.status,
            receipt["task_id"].as_string() == task.id,
            task.result == literal("publication:") + receipt["publication_id"].as_string(),
            or_(
                and_(task.status == "completed", receipt["decision"].as_string() == "accept"),
                and_(task.status == "cancelled", receipt["decision"].as_string() == "reject"),
            ),
        )
        .correlate(task)
    )


class ImprovementBacklogRepository:
    def __init__(self, sessions):
        self.sessions = sessions

    def assert_supported(self):
        with self.sessions() as session:
            if session.bind is None or session.bind.dialect.name != "sqlite":
                raise DomainError(
                    "IMPROVEMENT_BACKLOG_DATABASE_UNSUPPORTED",
                    "Backlog admission currently requires SQLite transaction fencing.",
                    409,
                )

    def analyses(self, baseline_ids):
        with self.sessions() as session:
            return [self.analysis_in_session(session, reference) for reference in baseline_ids]

    @staticmethod
    def analysis_in_session(session, reference):
        row = session.get(ImprovementRecordRow, reference)
        if row is None or row.kind != "analysis":
            raise DomainError("SELF_IMPROVEMENT_BASELINE_NOT_FOUND", "Unknown baseline.", 404)
        return Analysis.model_validate(row.payload)

    def admission_state(self, baseline_ids):
        with self.sessions() as session:
            return self.admission_state_in_session(session, baseline_ids)

    @staticmethod
    def admission_state_in_session(session, baseline_ids):
        rows = session.scalars(
            select(ImprovementRecordRow)
            .where(
                ImprovementRecordRow.kind == ENTRY_KIND,
                ImprovementRecordRow.baseline_id.in_(baseline_ids),
            )
            .limit(2049)
        ).all()
        if len(rows) > 2048:
            raise DomainError("IMPROVEMENT_BACKLOG_SCAN_LIMIT", "Backlog scan bound exceeded.", 409)
        admitted = {ImprovementBacklogEntry.model_validate(row.payload).proposal_id for row in rows}
        _, scopes = ImprovementBacklogRepository.active_scopes_in_session(session)
        return admitted, scopes

    def exhausted_evidence(self, scopes):
        with self.sessions() as session:
            return self.exhausted_evidence_in_session(session, scopes)

    @staticmethod
    def exhausted_evidence_in_session(session, scopes):
        if not scopes:
            return {}
        # A finalized delivery settles these findings for scheduling purposes only.
        # It contributes no performance measurements or promotion evidence.
        successor = aliased(TaskRow)
        settled_successor = exists(
            _reviewed_successors(successor).where(
                or_(_exhausted_task(successor), _reviewed_delivery(successor))
            )
        )
        rows = session.execute(
            select(ImprovementRecordRow, TaskRow.id)
            .join(TaskRow, TaskRow.id == ImprovementRecordRow.payload["task_id"].as_string())
            .where(
                ImprovementRecordRow.kind == ENTRY_KIND,
                ImprovementRecordRow.payload["scope_key"].as_string().in_(sorted(scopes)),
                or_(_exhausted_task(TaskRow), settled_successor),
            )
            .limit(MAX_EXHAUSTED_HISTORY + 1)
        ).all()
        if len(rows) > MAX_EXHAUSTED_HISTORY:
            raise DomainError(
                "IMPROVEMENT_BACKLOG_SCAN_LIMIT",
                "Matching exhausted history exceeds its bound.",
                409,
            )
        exhausted = {}
        for row, task_id in rows:
            entry = ImprovementBacklogEntry.model_validate(row.payload)
            if (row.id, row.baseline_id, task_id) != (entry.id, entry.baseline_id, entry.task_id):
                raise DomainError(
                    "IMPROVEMENT_BACKLOG_LINEAGE_INVALID", "Admission evidence changed.", 409
                )
            analysis, proposal = ImprovementBacklogRepository.validate_lineage(session, entry)
            exhausted.setdefault((entry.scope_key, entry.work_kind), set()).update(
                material_evidence(analysis, proposal)
            )
        return exhausted

    @staticmethod
    def active_rows(session):
        successor = aliased(TaskRow)
        active_successor = exists(
            _reviewed_successors(successor).where(active_task_scope(successor))
        )
        rows = session.execute(
            select(ImprovementRecordRow, TaskRow.status)
            .outerjoin(TaskRow, TaskRow.id == ImprovementRecordRow.payload["task_id"].as_string())
            .where(
                ImprovementRecordRow.kind == ENTRY_KIND,
                active_task_scope() | active_successor | TaskRow.id.is_(None),
            )
            .limit(MAX_ACTIVE_BACKLOG + 1)
        ).all()
        if len(rows) > MAX_ACTIVE_BACKLOG:
            raise DomainError(
                "IMPROVEMENT_BACKLOG_SCAN_LIMIT", "Active backlog exceeds its bound.", 409
            )
        scopes, analyses = set(), {}
        for row, task_state in rows:
            if task_state is None:
                raise DomainError(
                    "IMPROVEMENT_BACKLOG_TASK_MISSING", "An admitted task is missing.", 409
                )
            entry = ImprovementBacklogEntry.model_validate(row.payload)
            if entry.baseline_id not in analyses:
                analyses[entry.baseline_id] = ImprovementBacklogRepository.analysis_in_session(
                    session, entry.baseline_id
                )
            analysis = analyses[entry.baseline_id]
            proposal = next(
                (item for item in analysis.proposals if item.id == entry.proposal_id), None
            )
            if proposal is None:
                raise DomainError(
                    "IMPROVEMENT_BACKLOG_LINEAGE_INVALID", "Admission evidence changed.", 409
                )
            # Derive current semantic identity from immutable evidence. Older
            # entry hashes remain historical provenance and are never rewritten.
            scopes.add(scope_key(analysis, proposal))
        return rows, scopes

    @staticmethod
    def active_scopes_in_session(session):
        rows, scopes = ImprovementBacklogRepository.active_rows(session)
        return len(rows), scopes

    @staticmethod
    def draft_aware_capacity(session):
        """Park only settled drafts. Active semantic scopes remain reserved."""
        rows, _ = ImprovementBacklogRepository.active_rows(session)
        executable, parked_drafts = 0, set()
        for row, _ in rows:
            entry = ImprovementBacklogEntry.model_validate(row.payload)
            parent = session.get(TaskRow, entry.task_id)
            child = aliased(TaskRow)
            child_ids = _reviewed_successors(child, parent.id)
            active = session.scalars(
                select(TaskRow)
                .where(
                    active_task_scope(),
                    or_(
                        TaskRow.id == parent.id,
                        TaskRow.id.in_(child_ids),
                    ),
                )
                .limit(MAX_ACTIVE_BACKLOG + 1)
            ).all()
            if not active or len(active) > MAX_ACTIVE_BACKLOG:
                raise DomainError(
                    "IMPROVEMENT_BACKLOG_LINEAGE_INVALID",
                    "Active task lineage is inconsistent.",
                    409,
                )
            drafts = {task.id for task in active if settled_review_draft(session, task)}
            parked_drafts.update(drafts)
            executable += len(drafts) < len(active)
        return executable, len(parked_drafts)

    @staticmethod
    def validate_lineage(session, entry):
        analysis = ImprovementBacklogRepository.analysis_in_session(session, entry.baseline_id)
        proposal = next((item for item in analysis.proposals if item.id == entry.proposal_id), None)
        expected_id = digest(
            ["improvement-backlog-entry-v1", analysis.baseline.id, entry.proposal_id]
        )
        if (
            proposal is None
            or entry.baseline_id != analysis.baseline.id
            or entry.id != expected_id
            or entry.task_id != "task-improve-" + expected_id[:32]
            or proposal.status not in SELECTABLE
            or proposal.priority != entry.priority
            or proposal.weakness_id != entry.weakness_id
            or proposal.evidence_ids != entry.evidence_ids
            or scope_key(analysis, proposal) != entry.scope_key
            or (digest(proposal.experiment) if proposal.experiment is not None else None)
            != entry.experiment_digest
            or entry.work_kind
            != (
                "prepare_experiment"
                if proposal.status == "ready_for_review" and proposal.experiment is not None
                else "gather_evidence"
            )
        ):
            raise DomainError(
                "IMPROVEMENT_BACKLOG_LINEAGE_INVALID", "Admission evidence changed.", 409
            )
        return analysis, proposal

    @staticmethod
    def development_evidence_in_session(session, task_id):
        evidence, _, _ = ImprovementBacklogRepository.development_lineage_in_session(
            session, task_id
        )
        return evidence

    @staticmethod
    def development_lineage_in_session(session, task_id):
        """Return the validated inputs for one check, without retaining rows across calls."""
        root_id, reviewed_plan, review_rows = ImprovementBacklogRepository._reviewed_plan(
            session, task_id
        )
        rows = session.scalars(
            select(ImprovementRecordRow)
            .where(
                ImprovementRecordRow.kind == ENTRY_KIND,
                ImprovementRecordRow.payload["task_id"].as_string() == root_id,
            )
            .limit(2)
        ).all()
        if not rows and not root_id.startswith("task-improve-"):
            return None, None, None
        if len(rows) != 1:
            raise DomainError(
                "IMPROVEMENT_BACKLOG_LINEAGE_INVALID",
                "Recorded improvement origin is missing or ambiguous.",
                409,
            )
        row = rows[0]
        entry = ImprovementBacklogEntry.model_validate(row.payload)
        analysis, proposal = ImprovementBacklogRepository.validate_lineage(session, entry)
        if row.id != entry.id or row.baseline_id != entry.baseline_id or entry.task_id != root_id:
            raise DomainError(
                "IMPROVEMENT_BACKLOG_LINEAGE_INVALID", "Recorded improvement origin changed.", 409
            )
        observation_ids = set(entry.evidence_ids)
        if proposal.experiment:
            observation_ids.update(
                item.observation_id
                for item in (*proposal.experiment.primary, *proposal.experiment.regression)
            )
        evidence = ImprovementDevelopmentEvidence(
            entry=entry,
            analysis_digest=digest(analysis),
            proposal=proposal,
            observations=tuple(
                item for item in analysis.baseline.observations if item.id in observation_ids
            ),
            sources=analysis.baseline.sources,
            reviewed_plan=reviewed_plan,
        )
        return evidence, analysis, review_rows

    @staticmethod
    def _reviewed_plan(session, task_id):
        task = session.get(TaskRow, task_id)
        if task is None or task.parent_task_id is None:
            return task_id, None, None
        reviews = session.execute(
            select(ResultReviewRow, ResultArtifactContentRow, ModelExecutionRow)
            .join(ModelExecutionRow, ModelExecutionRow.execution_id == ResultReviewRow.execution_id)
            .outerjoin(
                ResultArtifactContentRow, ResultArtifactContentRow.review_id == ResultReviewRow.id
            )
            .where(
                ModelExecutionRow.task_id == task.parent_task_id,
                ResultReviewRow.payload["developmentTaskId"].as_string() == task_id,
            )
            .limit(2)
        ).all()
        if not reviews:
            return task_id, None, None

        from app.models.autonomous_worker import PlanningReviewResult
        from app.models.result_review import ResultReviewReceipt
        from app.self_improvement.scheduled_planning import is_scheduled_planning

        def invalid():
            return DomainError(
                "IMPROVEMENT_BACKLOG_LINEAGE_INVALID", "Reviewed planning lineage differs.", 409
            )

        if len(reviews) != 1:
            raise invalid()
        review, artifact, execution = reviews[0]
        receipt = ResultReviewReceipt.model_validate(review.payload)
        parent = session.get(TaskRow, task.parent_task_id)
        dependency = session.get(TaskDependencyRow, (task.id, task.parent_task_id))
        if (
            parent is None
            or parent.status != "completed"
            or parent.project_id != task.project_id
            or dependency is None
            or dependency.dependency_type != "requires"
            or artifact is None
            or execution.stage != "completed"
            or not is_scheduled_planning(execution.runtime_run_id)
            or receipt.decision != "accept"
            or review.decision != "accept"
            or receipt.taskId != parent.id
            or receipt.id != review.id
            or receipt.actorId != review.actor_id
            or receipt.commandId != review.command_id
            or receipt.executionId != execution.execution_id
            or review.execution_id != execution.execution_id
            or receipt.artifactId != artifact.artifact_id
            or receipt.resultHash != review.result_hash
            or execution.result_hash != artifact.content_hash
            or artifact.content_hash != review.result_hash
            or sha256(artifact.content.encode()).hexdigest() != artifact.content_hash
        ):
            raise invalid()
        plan = ReviewedImprovementPlan(
            development_task_id=task.id,
            artifact_id=artifact.artifact_id,
            review_id=review.id,
            result_hash=artifact.content_hash,
            result=PlanningReviewResult.model_validate_json(artifact.content),
        )
        return parent.id, plan, (task, review, execution)

    @staticmethod
    def admit_in_session(session, entry):
        state = session.get(SystemStateRow, 1)
        if state is None or state.emergency_stop:
            raise DomainError(
                "EMERGENCY_STOP_ACTIVE", "Emergency stop blocks improvement admission.", 423
            )
        analysis, proposal = ImprovementBacklogRepository.validate_lineage(session, entry)
        active_count, active_scopes = ImprovementBacklogRepository.active_scopes_in_session(session)
        if (
            entry.scope_key in active_scopes
            or session.get(ImprovementRecordRow, entry.id) is not None
        ):
            raise DomainError(
                "IMPROVEMENT_WORK_ALREADY_ADMITTED", "Matching work is already admitted.", 409
            )
        if active_count >= MAX_ACTIVE_BACKLOG:
            raise DomainError(
                "IMPROVEMENT_BACKLOG_SCAN_LIMIT", "Active backlog admission bound reached.", 409
            )
        exhausted = ImprovementBacklogRepository.exhausted_evidence_in_session(
            session, {entry.scope_key}
        ).get((entry.scope_key, entry.work_kind))
        if exhausted is not None and material_evidence(analysis, proposal) <= exhausted:
            raise DomainError(
                "IMPROVEMENT_EVIDENCE_ALREADY_EXHAUSTED",
                "Retry-exhausted work already covered the cited evidence.",
                409,
            )
        session.add(
            ImprovementRecordRow(
                id=entry.id,
                kind=ENTRY_KIND,
                baseline_id=entry.baseline_id,
                created_at=entry.selected_at,
                payload=entry.model_dump(mode="json"),
            )
        )

    def entries(self, *, limit=20):
        if not 1 <= limit <= 100:
            raise ValueError("invalid backlog page limit")
        with self.sessions() as session:
            rows = session.scalars(
                select(ImprovementRecordRow)
                .where(ImprovementRecordRow.kind == ENTRY_KIND)
                .order_by(ImprovementRecordRow.created_at.desc(), ImprovementRecordRow.id)
                .limit(limit)
            )
            return [ImprovementBacklogEntry.model_validate(row.payload) for row in rows]

    def items(self, *, offset=0, limit=20):
        if not 0 <= offset <= 100_000 or not 1 <= limit <= 100:
            raise ValueError("invalid backlog page bounds")
        with self.sessions() as session:
            rows = session.execute(
                select(ImprovementRecordRow, TaskRow.status)
                .outerjoin(
                    TaskRow, TaskRow.id == ImprovementRecordRow.payload["task_id"].as_string()
                )
                .where(ImprovementRecordRow.kind == ENTRY_KIND)
                .order_by(ImprovementRecordRow.created_at.desc(), ImprovementRecordRow.id)
                .offset(offset)
                .limit(limit)
            )
            result = []
            for row, status in rows:
                if status is None:
                    raise DomainError(
                        "IMPROVEMENT_BACKLOG_TASK_MISSING", "An admitted task is missing.", 409
                    )
                result.append(
                    ImprovementBacklogItem(
                        entry=ImprovementBacklogEntry.model_validate(row.payload),
                        task_status=status,
                    )
                )
            return result

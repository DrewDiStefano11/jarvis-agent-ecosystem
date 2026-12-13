"""Bind historical CI evidence to exact native admission under the existing fence."""

from datetime import UTC, datetime

from sqlalchemy import select

from app.db.models import AuditEventRow, TaskRow
from app.development_agent.context import ContextCommitGuard, refuse
from app.development_agent.dispatch import DevelopmentDispatchService, protected_storage
from app.development_agent.repository import DevelopmentAdmissionRow
from app.models.development_ci_correction import (
    CiCorrectionAdmissionBinding,
    CiCorrectionAdmissionStage,
)
from app.models.development_dispatch import DevelopmentAdmission
from app.models.domain import Task
from app.result_review.native_publication_correction import NativePublicationCorrectionService
from app.self_build.policy import digest

STAGED = "development.ci_correction.staged"
BOUND = "development.ci_correction.admission_bound"


def _fail():
    refuse("DEVELOPMENT_CI_CORRECTION_CONFLICT")


def _hash(stage):
    return digest(stage.model_dump(mode="json", exclude={"stage_digest"}))


class StagedCorrectionReader:
    """Add a restrictive check to the native approval's own commit guard."""

    def __init__(self, reader, verify):
        self.reader = reader
        self.verify = verify

    def inspect(self, actor, workspace_id, authority, selection, *, finalize):
        def authorize(context, guard):
            def transaction(session):
                self.verify(session, context)
                guard.in_transaction(session)

            return finalize(context, ContextCommitGuard(guard, transaction))

        return self.reader.inspect(actor, workspace_id, authority, selection, finalize=authorize)


class CiCorrectionAdmissionService:
    def __init__(self, app):
        self.app = app
        self.dispatches = DevelopmentDispatchService(app)
        self.corrections = NativePublicationCorrectionService(app.state.native_publication_watcher)

    def _source(self, session, operator, owner, context, request):
        source = request.source
        reviews = self.app.state.native_publication_review_service
        item, source_row, _ = reviews.position(
            session, operator, source.workspace_id, source.publication_id
        )
        self.dispatches.creation.workspace.authorize(owner, item.task_id, session)
        if not self.app.state.identity_service.check_permission_resource_access(
            operator.actor_id, "self_build.github.observe", "task", item.task_id, session=session
        ).allowed:
            _fail()
        evidence = self.corrections.history_for_delivery(session, source, item)
        task_row = session.get(TaskRow, context.task_id)
        state = context.code_state
        plan = item.publication.plan
        if (
            evidence is None
            or evidence.approval is None
            or evidence.approval.approval_digest != request.expected_investigation_approval_digest
            or item.publication.digest != source.delivery_digest
            or task_row is None
            or task_row.id == item.task_id
            or Task.model_validate(task_row.payload).correctionOfTaskId != item.task_id
            or task_row.project_id != source_row.project_id
            or state.repository_identity.casefold() != plan.repository_identity.casefold()
            or state.head_sha != plan.commit_sha
            or state.base_sha != plan.commit_sha
            or state.changes
        ):
            _fail()
        return item.task_id, plan.commit_sha

    def _record(self, session, request):
        events = session.scalars(
            select(AuditEventRow)
            .where(
                AuditEventRow.event_type == STAGED,
                AuditEventRow.payload["payload"]["investigationApprovalDigest"].as_string()
                == request.expected_investigation_approval_digest,
            )
            .limit(2)
        ).all()
        if not events:
            return None
        try:
            if len(events) != 1:
                _fail()
            event = events[0]
            result = CiCorrectionAdmissionStage.model_validate(event.payload["payload"]["stage"])
            if (
                result.task_id != event.task_id
                or result.staged_by != event.actor
                or result.stage_digest != _hash(result)
            ):
                _fail()
            return result
        except (KeyError, TypeError, ValueError):
            _fail()

    def _verify(self, session, operator, owner, context, request):
        source_task, commit = self._source(session, operator, owner, context, request)
        proof = dict(
            source=request.source,
            source_task_id=source_task,
            source_commit_sha=commit,
            investigation_approval_digest=request.expected_investigation_approval_digest,
            task_id=context.task_id,
            workspace_id=context.workspace_id,
            plan_hash=request.expected_plan_hash,
            execution_actor_id=owner.actor_id,
        )
        stage = self._record(session, request)
        if stage is not None and any(getattr(stage, key) != value for key, value in proof.items()):
            _fail()
        return stage, proof

    def _bind_admission(self, session, operator, stage, pending):
        stored = pending or session.get(DevelopmentAdmissionRow, stage.task_id)
        if stored is None:
            _fail()
        admission = DevelopmentAdmission.model_validate(stored.payload)
        if (
            admission.plan.task_id != stage.task_id
            or admission.plan.workspace_id != stage.workspace_id
            or admission.plan.plan_hash != stage.plan_hash
            or admission.approved_by != operator.actor_id
            or stored.integrity_digest != digest(stored.payload)
        ):
            _fail()
        binding = CiCorrectionAdmissionBinding(
            stage_digest=stage.stage_digest,
            task_id=stage.task_id,
            workspace_id=stage.workspace_id,
            plan_hash=stage.plan_hash,
            admission_approval_id=admission.approval_id,
            admission_digest=stored.integrity_digest,
            approved_by=operator.actor_id,
        )
        events = session.scalars(
            select(AuditEventRow)
            .where(AuditEventRow.event_type == BOUND, AuditEventRow.task_id == stage.task_id)
            .limit(2)
        ).all()
        payload = {"binding": binding.model_dump(mode="json")}
        if pending and not events:
            workspace = self.dispatches.repository.lookup(session, stage.workspace_id)
            self.dispatches.creation.git.event(session, workspace, operator, BOUND, payload)
        elif (
            pending
            or len(events) != 1
            or events[0].actor != operator.actor_id
            or events[0].payload.get("payload") != payload
        ):
            _fail()

    @protected_storage
    def stage(self, operator, workspace_id, request):
        owner = self.dispatches.runtime.authenticate_actor(request.execution_actor_id)

        def finalize(context, guard):
            with self.dispatches.repository.leases._write() as session:
                row, plan = self.dispatches.plan(
                    session, owner, request.authority, context, request.limits
                )
                self.dispatches.creation.operator(operator, row, session)
                if plan.plan_hash != request.expected_plan_hash:
                    _fail()
                stage, proof = self._verify(session, operator, owner, context, request)
                if stage is None:
                    if session.get(DevelopmentAdmissionRow, row.task_id) is not None:
                        _fail()
                    candidate = CiCorrectionAdmissionStage(
                        **proof,
                        staged_by=operator.actor_id,
                        staged_at=datetime.now(UTC),
                        stage_digest="0" * 64,
                    )
                    stage = candidate.model_copy(update={"stage_digest": _hash(candidate)})
                    self.dispatches.creation.git.event(
                        session,
                        row,
                        operator,
                        STAGED,
                        dict(
                            investigationApprovalDigest=stage.investigation_approval_digest,
                            stage=stage.model_dump(mode="json"),
                        ),
                    )
                guard.in_transaction(session)
                return stage

        stage = self.dispatches.reader.inspect(
            owner, workspace_id, request.authority, request.selection, finalize=finalize
        )
        self.dispatches.repository.leases.repository.refresh_event_cursor()
        return stage

    @protected_storage
    def approve(self, operator, workspace_id, request):
        owner = self.dispatches.runtime.authenticate_actor(request.execution_actor_id)
        # Use a dedicated per-call service. The normal route and all persisted
        # policy hashes retain their existing reader and approval semantics.
        admission = DevelopmentDispatchService(self.app)

        def verify(session, context):
            pending = [
                row
                for row in session.new
                if isinstance(row, DevelopmentAdmissionRow) and row.task_id == context.task_id
            ]
            if len(pending) > 1:
                _fail()
            stage, _ = self._verify(session, operator, owner, context, request)
            if stage is None or stage.stage_digest != request.expected_stage_digest:
                _fail()
            self._bind_admission(session, operator, stage, pending[0] if pending else None)

        admission.reader = StagedCorrectionReader(admission.reader, verify)
        return admission.admit(
            operator,
            owner,
            workspace_id,
            request.authority,
            request.selection,
            request.limits,
            request.expected_plan_hash,
        )

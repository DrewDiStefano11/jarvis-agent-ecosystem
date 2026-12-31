"""Typed development review endpoints. Handlers contain no SQL or execution grants."""

from fastapi import APIRouter, Request

from app.development_agent.ci_correction import CiCorrectionAdmissionService
from app.models.development_baseline import BaselineSummary
from app.models.development_ci_correction import (
    ApproveStagedCiCorrectionAdmission,
    CiCorrectionAdmissionStage,
    StageCiCorrectionAdmission,
)
from app.models.development_dispatch import (
    AdmissionPlan,
    DevelopmentAdmission,
    DevelopmentIteration,
)
from app.models.development_lineage import (
    ApproveCorrectionWorkspace,
    LineagePlan,
    LineageRecord,
    PreviewCorrectionWorkspace,
)
from app.models.development_native import (
    CommitValidationPreview,
    NativeQueueSelection,
    PreviewDevelopmentNative,
    QueueDevelopmentCommit,
    QueueDevelopmentPublication,
)
from app.models.development_review import (
    ApproveDevelopmentAdmission,
    CaptureDevelopmentBaseline,
    PrepareDevelopmentCommit,
    PreviewDevelopmentAdmission,
    ReadDevelopmentAdmission,
    RunDevelopmentIteration,
)
from app.models.domain import TypedApiResponse
from app.models.git_applied_source import AppliedCommitPreparation
from app.models.operational_authorization import ApproveOperatingSourceValidation
from app.models.source_edit_planning import EditingPlanRecord
from app.models.source_validation_approval import (
    ApproveQueuedSourceValidation,
    QueuedSourceValidation,
)
from app.models.validation_execution import ExecutionPlan
from app.models.validation_journal import JournalApproval
from app.remote_control.router import Actor as Operator
from app.self_build.router import Actor

router = APIRouter(prefix="/api/development/workspaces", tags=["development review"])
operator_router = APIRouter(
    prefix="/api/remote/development/workspaces", tags=["authenticated development review"]
)


@router.post("/{workspace_id}/admission/preview", response_model=TypedApiResponse[AdmissionPlan])
def preview(
    workspace_id: str, body: PreviewDevelopmentAdmission, request: Request, principal: Actor
):
    return TypedApiResponse(
        data=request.app.state.development_review_service.preview(principal, workspace_id, body)
    )


@router.post(
    "/{workspace_id}/admission/preview-qualified", response_model=TypedApiResponse[AdmissionPlan]
)
async def preview_qualified(
    workspace_id: str, body: PreviewDevelopmentAdmission, request: Request, principal: Actor
):
    return TypedApiResponse(
        data=await request.app.state.development_review_service.preview_qualified(
            principal, workspace_id, body
        )
    )


@operator_router.post(
    "/{workspace_id}/admission/approve", response_model=TypedApiResponse[DevelopmentAdmission]
)
def approve(
    workspace_id: str, body: ApproveDevelopmentAdmission, request: Request, principal: Operator
):
    return TypedApiResponse(
        data=request.app.state.development_review_service.approve(principal, workspace_id, body)
    )


@operator_router.post(
    "/{workspace_id}/admission/ci-correction/stage",
    response_model=TypedApiResponse[CiCorrectionAdmissionStage],
)
def stage_ci_correction(
    workspace_id: str, body: StageCiCorrectionAdmission, request: Request, principal: Operator
):
    service = CiCorrectionAdmissionService(request.app)
    return TypedApiResponse(data=service.stage(principal, workspace_id, body))


@operator_router.post(
    "/{workspace_id}/admission/ci-correction/approve",
    response_model=TypedApiResponse[DevelopmentAdmission],
)
def approve_ci_correction(
    workspace_id: str,
    body: ApproveStagedCiCorrectionAdmission,
    request: Request,
    principal: Operator,
):
    service = CiCorrectionAdmissionService(request.app)
    return TypedApiResponse(data=service.approve(principal, workspace_id, body))


@router.post(
    "/{workspace_id}/admission/read", response_model=TypedApiResponse[DevelopmentAdmission]
)
def read(workspace_id: str, body: ReadDevelopmentAdmission, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.development_review_service.read(principal, workspace_id, body)
    )


@router.post("/{workspace_id}/iterations", response_model=TypedApiResponse[DevelopmentIteration])
async def iterate(
    workspace_id: str, body: RunDevelopmentIteration, request: Request, principal: Actor
):
    return TypedApiResponse(
        data=await request.app.state.development_executor.execute(
            principal,
            workspace_id,
            body.authority,
            body.selection,
            body.command_id,
        )
    )


@router.post(
    "/{workspace_id}/iterations/{dispatch_id}/source-review",
    response_model=TypedApiResponse[EditingPlanRecord],
)
def source_review(
    workspace_id: str,
    dispatch_id: str,
    body: ReadDevelopmentAdmission,
    request: Request,
    principal: Actor,
):
    return TypedApiResponse(
        data=request.app.state.development_review_service.editing(
            principal, workspace_id, dispatch_id, body
        )
    )


@router.post(
    "/{workspace_id}/iterations/{dispatch_id}/baseline",
    response_model=TypedApiResponse[BaselineSummary],
)
def baseline(
    workspace_id: str,
    dispatch_id: str,
    body: CaptureDevelopmentBaseline,
    request: Request,
    principal: Actor,
):
    service = request.app.state.development_baseline_service
    return TypedApiResponse(
        data=service.summary(
            service.capture(
                principal,
                workspace_id,
                body.authority,
                dispatch_id,
                body.mutation,
            )
        )
    )


@router.post("/{workspace_id}/correction/preview", response_model=TypedApiResponse[LineagePlan])
def correction_preview(
    workspace_id: str, body: PreviewCorrectionWorkspace, request: Request, principal: Actor
):
    return TypedApiResponse(
        data=request.app.state.development_lineage_service.preview(principal, workspace_id, body)
    )


@operator_router.post(
    "/{workspace_id}/correction/approve", response_model=TypedApiResponse[LineageRecord]
)
def correction_approve(
    workspace_id: str, body: ApproveCorrectionWorkspace, request: Request, principal: Operator
):
    owner = request.app.state.agent_runtime_service.authenticate_actor(body.execution_actor_id)
    return TypedApiResponse(
        data=request.app.state.development_lineage_service.approve(
            principal, owner, workspace_id, body
        )
    )


@router.post(
    "/{workspace_id}/iterations/{dispatch_id}/commit-preparation",
    response_model=TypedApiResponse[AppliedCommitPreparation],
)
def prepare_commit(
    workspace_id: str,
    dispatch_id: str,
    body: PrepareDevelopmentCommit,
    request: Request,
    principal: Actor,
):
    return TypedApiResponse(
        data=request.app.state.development_executor.prepare_commit(
            principal, workspace_id, body.authority, dispatch_id, body.mutation, body.preparation
        )
    )


@router.post(
    "/{workspace_id}/iterations/{dispatch_id}/native-commit/preview",
    response_model=TypedApiResponse[CommitValidationPreview],
)
def native_commit_preview(
    workspace_id: str,
    dispatch_id: str,
    body: PreviewDevelopmentNative,
    request: Request,
    principal: Actor,
):
    from app.development_agent.native_queue import preview_commit

    return TypedApiResponse(
        data=preview_commit(
            request.app.state.development_executor,
            principal,
            workspace_id,
            body.authority,
            dispatch_id,
            body.execution,
        )
    )


@operator_router.post(
    "/{workspace_id}/iterations/{dispatch_id}/native-commit/queue",
    response_model=TypedApiResponse[NativeQueueSelection],
)
def queue_native_commit(
    workspace_id: str,
    dispatch_id: str,
    body: QueueDevelopmentCommit,
    request: Request,
    principal: Operator,
):
    from app.development_agent.native_queue import enqueue

    owner = request.app.state.agent_runtime_service.authenticate_actor(body.execution_actor_id)
    return TypedApiResponse(
        data=enqueue(
            request.app.state.development_executor,
            principal,
            owner,
            workspace_id,
            dispatch_id,
            body,
            kind="commit",
        )
    )


@router.post(
    "/{workspace_id}/iterations/{dispatch_id}/native-commit/queue/operating-policy",
    response_model=TypedApiResponse[NativeQueueSelection],
)
def queue_policy_commit(
    workspace_id: str,
    dispatch_id: str,
    body: QueueDevelopmentCommit,
    request: Request,
    principal: Actor,
):
    from app.development_agent.native_queue import enqueue

    return TypedApiResponse(
        data=enqueue(
            request.app.state.development_executor,
            None,
            principal,
            workspace_id,
            dispatch_id,
            body,
            kind="commit",
        )
    )


@operator_router.post(
    "/{workspace_id}/iterations/{dispatch_id}/native-commit/validation/preview",
    response_model=TypedApiResponse[ExecutionPlan],
)
def preview_source_validation(
    workspace_id: str,
    dispatch_id: str,
    body: QueuedSourceValidation,
    request: Request,
    principal: Operator,
):
    from app.development_agent.source_validation_approval import preview_queued_source_validation

    return TypedApiResponse(
        data=preview_queued_source_validation(
            request.app, principal, workspace_id, dispatch_id, body
        )
    )


@operator_router.post(
    "/{workspace_id}/iterations/{dispatch_id}/native-commit/validation/approve",
    response_model=TypedApiResponse[JournalApproval],
)
def approve_source_validation(
    workspace_id: str,
    dispatch_id: str,
    body: ApproveQueuedSourceValidation,
    request: Request,
    principal: Operator,
):
    from app.development_agent.source_validation_approval import approve_queued_source_validation

    return TypedApiResponse(
        data=approve_queued_source_validation(
            request.app, principal, workspace_id, dispatch_id, body
        )
    )


@router.post(
    "/{workspace_id}/iterations/{dispatch_id}/native-commit/validation/operating-policy",
    response_model=TypedApiResponse[JournalApproval],
)
def approve_policy_source_validation(
    workspace_id: str,
    dispatch_id: str,
    body: ApproveOperatingSourceValidation,
    request: Request,
    principal: Actor,
):
    from app.development_agent.source_validation_approval import approve_policy_source_validation

    return TypedApiResponse(
        data=approve_policy_source_validation(
            request.app, principal, workspace_id, dispatch_id, body
        )
    )


@operator_router.post(
    "/{workspace_id}/iterations/{dispatch_id}/publication/queue",
    response_model=TypedApiResponse[NativeQueueSelection],
)
def queue_publication(
    workspace_id: str,
    dispatch_id: str,
    body: QueueDevelopmentPublication,
    request: Request,
    principal: Operator,
):
    from app.development_agent.native_queue import enqueue

    owner = request.app.state.agent_runtime_service.authenticate_actor(body.execution_actor_id)
    return TypedApiResponse(
        data=enqueue(
            request.app.state.development_executor,
            principal,
            owner,
            workspace_id,
            dispatch_id,
            body,
            kind="publication",
        )
    )


@router.post(
    "/{workspace_id}/iterations/{dispatch_id}/publication/queue/operating-policy",
    response_model=TypedApiResponse[NativeQueueSelection],
)
def queue_policy_publication(
    workspace_id: str,
    dispatch_id: str,
    body: QueueDevelopmentPublication,
    request: Request,
    principal: Actor,
):
    from app.development_agent.native_queue import enqueue

    return TypedApiResponse(
        data=enqueue(
            request.app.state.development_executor,
            None,
            principal,
            workspace_id,
            dispatch_id,
            body,
            kind="publication",
        )
    )

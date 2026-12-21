from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.agent_runtime.authorization import RuntimeActorContext
from app.autonomous_worker.router import actor
from app.models.domain import TypedApiResponse
from app.models.git_inspection import (
    InspectRepositoryRequest,
    RepositoryInspection,
    RepositoryInspectionPlan,
)
from app.models.operational_authorization import PolicyWorkspaceRequest, WorkspacePolicyEvaluation
from app.models.self_build import (
    AbandonWorkspaceRequest,
    ReserveWorkspaceRequest,
    WorkspaceAbandonPlan,
    WorkspaceIntent,
    WorkspacePlan,
    WorkspaceReservation,
)
from app.models.workspace_creation import (
    CreateWorkspaceRequest,
    PreviewWorkspaceCreation,
    WorkspaceCreationPlan,
    WorkspaceCreationRecord,
)

router = APIRouter(prefix="/api/self-build/workspaces", tags=["self-build"])
Actor = Annotated[RuntimeActorContext, Depends(actor)]


@router.post("/preview", response_model=TypedApiResponse[WorkspacePlan])
def preview(body: WorkspaceIntent, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_workspace_service.preview(runtime_actor, body)
    )


@router.post("/reserve", response_model=TypedApiResponse[WorkspaceReservation])
def reserve(body: ReserveWorkspaceRequest, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_workspace_service.reserve(runtime_actor, body)
    )


@router.post(
    "/operating-policy/evaluate", response_model=TypedApiResponse[WorkspacePolicyEvaluation]
)
def evaluate_policy(body: PolicyWorkspaceRequest, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_workspace_service.evaluate_policy_reservation(
            runtime_actor, body
        )
    )


@router.post("/operating-policy/reserve", response_model=TypedApiResponse[WorkspaceReservation])
def reserve_under_policy(body: PolicyWorkspaceRequest, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_workspace_service.reserve_under_policy(
            runtime_actor, body
        )
    )


@router.get("/{workspace_id}", response_model=TypedApiResponse[WorkspaceReservation])
def read(workspace_id: str, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_workspace_service.read(runtime_actor, workspace_id)
    )


@router.post("/{workspace_id}/abandon", response_model=TypedApiResponse[WorkspaceReservation])
def abandon(
    workspace_id: str, body: AbandonWorkspaceRequest, request: Request, runtime_actor: Actor
):
    return TypedApiResponse(
        data=request.app.state.self_build_workspace_service.abandon(
            runtime_actor, workspace_id, body
        )
    )


@router.post(
    "/{workspace_id}/repository-inspections/preview",
    response_model=TypedApiResponse[RepositoryInspectionPlan],
)
def preview_inspection(workspace_id: str, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_git_service.preview(runtime_actor, workspace_id)
    )


@router.post(
    "/{workspace_id}/repository-inspections", response_model=TypedApiResponse[RepositoryInspection]
)
def inspect_repository(
    workspace_id: str, body: InspectRepositoryRequest, request: Request, runtime_actor: Actor
):
    return TypedApiResponse(
        data=request.app.state.self_build_git_service.inspect(runtime_actor, workspace_id, body)
    )


@router.get(
    "/{workspace_id}/repository-inspections/{inspection_id}",
    response_model=TypedApiResponse[RepositoryInspection],
)
def read_inspection(workspace_id: str, inspection_id: str, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_git_service.read(
            runtime_actor, workspace_id, inspection_id
        )
    )


@router.get(
    "/{workspace_id}/abandon/preview", response_model=TypedApiResponse[WorkspaceAbandonPlan]
)
def preview_abandon(workspace_id: str, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_workspace_service.preview_abandon(
            runtime_actor, workspace_id
        )
    )


@router.post(
    "/{workspace_id}/creation/preview", response_model=TypedApiResponse[WorkspaceCreationPlan]
)
def preview_creation(
    workspace_id: str, body: PreviewWorkspaceCreation, request: Request, runtime_actor: Actor
):
    return TypedApiResponse(
        data=request.app.state.self_build_creation_service.preview(
            runtime_actor, workspace_id, body.inspection_id
        )
    )


@router.post("/{workspace_id}/creation", response_model=TypedApiResponse[WorkspaceCreationRecord])
def create_workspace(
    workspace_id: str, body: CreateWorkspaceRequest, request: Request, runtime_actor: Actor
):
    return TypedApiResponse(
        data=request.app.state.self_build_creation_service.create(runtime_actor, workspace_id, body)
    )


@router.get("/{workspace_id}/creation", response_model=TypedApiResponse[WorkspaceCreationRecord])
def read_creation(workspace_id: str, request: Request, runtime_actor: Actor):
    return TypedApiResponse(
        data=request.app.state.self_build_creation_service.read(runtime_actor, workspace_id)
    )

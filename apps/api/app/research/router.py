"""Native bounded research endpoints; operator reviews use existing bearer authority."""

from typing import Annotated

from fastapi import APIRouter, Depends, Header, Request, Response

from app.agent_runtime.authorization import RuntimeActorContext
from app.core.errors import DomainError
from app.models.domain import TypedApiResponse
from app.models.research_execution import (
    AdvanceResearch,
    ApproveResearch,
    EvaluateRepository,
    Hash,
    PreviewResearch,
    RepositoryEvaluation,
    RepositoryPin,
    ResearchPlan,
    ResearchProgress,
    SearchEvaluations,
)
from app.models.research_import import (
    ResearchImportApproval,
    ResearchImportPlan,
    ResearchImportReceipt,
    ResearchImportSelection,
)
from app.remote_control.router import Actor as Operator
from app.research.imports import RepositoryImport

router = APIRouter(prefix="/api/research/github", tags=["native repository research"])


def principal(request: Request, x_jarvis_actor_id: Annotated[str | None, Header()] = None):
    return request.app.state.agent_runtime_service.authenticate_actor(x_jarvis_actor_id)


Actor = Annotated[RuntimeActorContext, Depends(principal)]


@router.post("/plans", response_model=TypedApiResponse[ResearchPlan])
def preview(body: PreviewResearch, request: Request, actor: Actor, response: Response):
    response.headers["Cache-Control"] = "no-store"
    return TypedApiResponse(
        data=request.app.state.repository_research_service.preview(
            actor, body.authority, body.scope
        )
    )


@router.post("/plans/{plan_hash}/approve", response_model=TypedApiResponse[str])
def approve(plan_hash: Hash, body: ApproveResearch, request: Request, operator: Operator):
    if body.expected_plan_hash != plan_hash:
        raise DomainError(
            "RESEARCH_PLAN_CHANGED", "Approve the exact displayed research plan.", 409
        )
    return TypedApiResponse(
        data=request.app.state.repository_research_service.approve(
            operator, plan_hash, valid_for_seconds=body.valid_for_seconds
        )
    )


@router.post("/plans/{plan_hash}/advance", response_model=TypedApiResponse[ResearchProgress])
def advance(plan_hash: Hash, body: AdvanceResearch, request: Request, actor: Actor):
    return TypedApiResponse(
        data=request.app.state.repository_research_service.advance(
            actor, body.authority, plan_hash, body.approval_id
        )
    )


@router.get(
    "/records/{record_id}",
    response_model=TypedApiResponse[ResearchPlan | ResearchProgress | RepositoryEvaluation],
)
def read(record_id: Hash, request: Request, actor: Actor):
    return TypedApiResponse(
        data=request.app.state.repository_research_service.read(actor, record_id)
    )


@router.post("/evaluations", response_model=TypedApiResponse[RepositoryEvaluation])
def evaluate(body: EvaluateRepository, request: Request, operator: Operator):
    return TypedApiResponse(
        data=request.app.state.repository_research_service.evaluate(operator, body)
    )


@router.post("/evaluations/find", response_model=TypedApiResponse[RepositoryEvaluation | None])
def find(body: RepositoryPin, request: Request, actor: Actor):
    return TypedApiResponse(
        data=request.app.state.repository_research_service.find_evaluation(actor, body)
    )


@router.post("/evaluations/search", response_model=TypedApiResponse[list[RepositoryEvaluation]])
def search(body: SearchEvaluations, request: Request, actor: Actor):
    return TypedApiResponse(
        data=request.app.state.repository_research_service.search_evaluations(actor, body)
    )


@router.post("/imports/preview", response_model=TypedApiResponse[ResearchImportPlan])
def preview_import(body: ResearchImportSelection, request: Request, operator: Operator):
    return TypedApiResponse(data=RepositoryImport(request.app).preview(operator, body))


@router.post("/imports/approve", response_model=TypedApiResponse[ResearchImportReceipt])
def approve_import(body: ResearchImportApproval, request: Request, operator: Operator):
    return TypedApiResponse(data=RepositoryImport(request.app).approve(operator, body))


@router.get("/imports/{approval_id}/bundle", response_class=Response)
def import_bundle(approval_id: Hash, request: Request, operator: Operator):
    return Response(
        RepositoryImport(request.app).download(operator, approval_id),
        media_type="application/zip",
        headers={
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="jarvis-source-{approval_id}.zip"',
            "X-Content-Type-Options": "nosniff",
        },
    )

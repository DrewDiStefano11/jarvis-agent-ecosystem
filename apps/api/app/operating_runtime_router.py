"""Typed local endpoints for narrowly lease-bound operating grants."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.agent_runtime.authorization import RuntimeActorContext
from app.autonomous_worker.router import actor
from app.models.agent_runtime import AgentRunSnapshot, RuntimeCommandResult
from app.models.domain import TypedApiResponse
from app.models.operational_authorization import (
    AcceptedArtifactReadback,
    ApprovedOperatingPolicy,
    OperatingHeartbeatRequest,
    RuntimeGrant,
    RuntimeGrantIntent,
    RuntimeGrantPreview,
    RuntimeGrantRequest,
    SignedArtifactReadback,
    StandingIntent,
    UseRuntimeGrant,
)

router = APIRouter(prefix="/api/operating-runtime", tags=["operating runtime grants"])
Actor = Annotated[RuntimeActorContext, Depends(actor)]


@router.post("/standing", response_model=TypedApiResponse[ApprovedOperatingPolicy])
def standing(body: StandingIntent, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.operating_authorization.issue_standing(principal, body)
    )


@router.post("/standing/receipt", response_model=TypedApiResponse[AcceptedArtifactReadback])
def installed_receipt(body: StandingIntent, request: Request, principal: Actor):
    service = request.app.state.operating_authorization
    approval = service.issue_standing(principal, body)
    return TypedApiResponse(data=service.standing_receipt(principal, approval.policy_id))


@router.post("/standing/readback", response_model=TypedApiResponse[AcceptedArtifactReadback])
def submit_readback(body: SignedArtifactReadback, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.operating_authorization.accept_standing_readback(principal, body)
    )


@router.post("/preview", response_model=TypedApiResponse[RuntimeGrantPreview])
def preview(body: RuntimeGrantIntent, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.operating_runtime_grants.preview(principal, body)
    )


@router.post("/grants", response_model=TypedApiResponse[RuntimeGrant])
def grant(body: RuntimeGrantRequest, request: Request, principal: Actor):
    return TypedApiResponse(data=request.app.state.operating_runtime_grants.issue(principal, body))


@router.post("/run", response_model=TypedApiResponse[AgentRunSnapshot])
def read_run(body: UseRuntimeGrant, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.operating_runtime_grants.read_run(principal, body)
    )


@router.post("/heartbeat", response_model=TypedApiResponse[RuntimeCommandResult])
def heartbeat(body: OperatingHeartbeatRequest, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.operating_runtime_grants.heartbeat(principal, body, body.command)
    )

"""Typed local endpoints for narrowly lease-bound operating grants."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from app.agent_runtime.authorization import RuntimeActorContext
from app.autonomous_worker.router import actor
from app.models.agent_runtime import AgentRunSnapshot, RuntimeCommandResult
from app.models.domain import TypedApiResponse
from app.models.operational_authorization import (
    OperatingHeartbeatRequest,
    RuntimeGrant,
    RuntimeGrantIntent,
    RuntimeGrantPreview,
    RuntimeGrantRequest,
    UseRuntimeGrant,
)

router = APIRouter(prefix="/api/operating-runtime", tags=["operating runtime grants"])
Actor = Annotated[RuntimeActorContext, Depends(actor)]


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

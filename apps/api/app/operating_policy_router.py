"""Human policy approval and verifier evidence submission on the existing operator channel."""

from fastapi import APIRouter, Request

from app.models.domain import TypedApiResponse
from app.models.operational_authorization import (
    AcceptedArtifactReadback,
    ApprovedOperatingPolicy,
    ApproveOperatingPolicy,
    PolicyRevocation,
    RevokeOperatingPolicy,
    SignedArtifactReadback,
)
from app.models.self_build import Identifier
from app.remote_control.router import Actor

router = APIRouter(prefix="/api/remote/operating-policies", tags=["operating authorization"])


@router.post("/approve", response_model=TypedApiResponse[ApprovedOperatingPolicy])
def approve(body: ApproveOperatingPolicy, request: Request, principal: Actor):
    return TypedApiResponse(data=request.app.state.operating_authorization.approve(principal, body))


@router.post("/{policy_id}/revoke", response_model=TypedApiResponse[PolicyRevocation])
def revoke(policy_id: Identifier, body: RevokeOperatingPolicy, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.operating_authorization.revoke(principal, policy_id, body)
    )


@router.post("/artifact-readbacks", response_model=TypedApiResponse[AcceptedArtifactReadback])
def accept_readback(body: SignedArtifactReadback, request: Request, principal: Actor):
    return TypedApiResponse(
        data=request.app.state.operating_authorization.accept_readback(principal, body)
    )

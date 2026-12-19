"""Local model operator review of exact qualification profiles."""

from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request

from app.model_qualification.review import approve_profile, review_profile
from app.models.domain import TypedApiResponse
from app.models.local_qualification import ApproveLocalQualification, LocalQualificationView
from app.provider_configuration.router import (
    configuration_actor,
    private_response,
    require_local_operator_origin,
)

router = APIRouter(
    prefix="/api/local-model-qualification",
    tags=["model configuration"],
    dependencies=[Depends(private_response)],
)


@router.get("/{fingerprint}", response_model=TypedApiResponse[LocalQualificationView])
def review_local_profile(
    fingerprint: Annotated[str, Path(pattern=r"^[a-f0-9]{64}$")], request: Request
):
    require_local_operator_origin(request)
    actor = configuration_actor(request)
    configuration = request.app.state.provider_configuration_service
    with configuration.repository.sessions() as session:
        configuration.authorize(actor, session)
    return TypedApiResponse(data=review_profile(request.app.state.settings, fingerprint))


@router.post("/roles/approve", response_model=TypedApiResponse[LocalQualificationView])
async def approve_local_role(body: ApproveLocalQualification, request: Request):
    require_local_operator_origin(request)
    actor = configuration_actor(request)
    configuration = request.app.state.provider_configuration_service

    def authorize():
        with configuration.repository.sessions() as session:
            configuration.authorize(actor, session)

    authorize()
    return TypedApiResponse(
        data=await approve_profile(
            request.app.state.settings, request.app.state.model_router, body, authorize
        )
    )

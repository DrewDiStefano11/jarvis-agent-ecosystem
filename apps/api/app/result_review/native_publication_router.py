"""Native PR delivery review transport; source proof and transactions stay in service."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from app.agent_runtime.authorization import RuntimeActorContext
from app.core.errors import DomainError
from app.models.domain import TypedApiResponse
from app.models.native_publication_correction import (
    ApproveNativePublicationCorrection,
    NativePublicationCorrection,
    ProposeNativePublicationCorrection,
)
from app.models.native_publication_observation import (
    NativePublicationObservation,
    ObserveNativePublication,
)
from app.models.native_publication_review import (
    NativePublicationReviewItem,
    NativePublicationReviewReceipt,
    ReviewNativePublicationCommand,
)
from app.models.native_publication_watch import (
    NativePublicationWatchReceipt,
    NativePublicationWatchTarget,
)
from app.models.self_build import Digest, Identifier
from app.remote_control.router import actor as authenticated_operator
from app.result_review.native_publication_correction import NativePublicationCorrectionService

router = APIRouter(tags=["native PR delivery review"])


def configured_operator(request: Request):
    if getattr(request.app.state, "remote_control_service", None) is None:
        raise DomainError(
            "NATIVE_PUBLICATION_REVIEW_UNCONFIGURED", "Configure independent operator access.", 503
        )
    return authenticated_operator(request)


Operator = Annotated[RuntimeActorContext, Depends(configured_operator)]


@router.post(
    "/{workspace_id}/{publication_id}/observe",
    response_model=TypedApiResponse[NativePublicationObservation],
)
def observe(
    workspace_id: Identifier,
    publication_id: Identifier,
    body: ObserveNativePublication,
    request: Request,
    actor: Operator,
):
    from app.result_review.post_publication import observe as collect

    return TypedApiResponse(data=collect(request.app, actor, workspace_id, publication_id, body))


@router.get(
    "/{workspace_id}/{publication_id}/watch",
    response_model=TypedApiResponse[NativePublicationWatchReceipt | None],
)
def watch_receipt(
    workspace_id: Identifier,
    publication_id: Identifier,
    delivery_digest: Annotated[Digest, Query()],
    request: Request,
    actor: Operator,
):
    target = NativePublicationWatchTarget(
        workspace_id=workspace_id, publication_id=publication_id, delivery_digest=delivery_digest
    )
    return TypedApiResponse(
        data=request.app.state.native_publication_watcher.current(actor, target)
    )


@router.get(
    "/{workspace_id}/{publication_id}/correction",
    response_model=TypedApiResponse[NativePublicationCorrection | None],
)
def correction(
    workspace_id: Identifier,
    publication_id: Identifier,
    delivery_digest: Annotated[Digest, Query()],
    request: Request,
    actor: Operator,
):
    target = NativePublicationWatchTarget(
        workspace_id=workspace_id, publication_id=publication_id, delivery_digest=delivery_digest
    )
    service = NativePublicationCorrectionService(request.app.state.native_publication_watcher)
    return TypedApiResponse(data=service.current(actor, target))


@router.post(
    "/{workspace_id}/{publication_id}/correction",
    response_model=TypedApiResponse[NativePublicationCorrection],
)
def propose_correction(
    workspace_id: Identifier,
    publication_id: Identifier,
    body: ProposeNativePublicationCorrection,
    request: Request,
    actor: Operator,
):
    target = NativePublicationWatchTarget(
        workspace_id=workspace_id,
        publication_id=publication_id,
        delivery_digest=body.delivery_digest,
    )
    service = NativePublicationCorrectionService(request.app.state.native_publication_watcher)
    return TypedApiResponse(data=service.propose(actor, target, body.expected_observation_digest))


@router.post(
    "/{workspace_id}/{publication_id}/correction/approve",
    response_model=TypedApiResponse[NativePublicationCorrection],
)
def approve_correction(
    workspace_id: Identifier,
    publication_id: Identifier,
    body: ApproveNativePublicationCorrection,
    request: Request,
    actor: Operator,
):
    target = NativePublicationWatchTarget(
        workspace_id=workspace_id,
        publication_id=publication_id,
        delivery_digest=body.delivery_digest,
    )
    service = NativePublicationCorrectionService(request.app.state.native_publication_watcher)
    return TypedApiResponse(data=service.approve(actor, target, body))


@router.get(
    "/{workspace_id}/{publication_id}/review",
    response_model=TypedApiResponse[NativePublicationReviewItem],
)
def preview(
    workspace_id: Identifier, publication_id: Identifier, request: Request, actor: Operator
):
    return TypedApiResponse(
        data=request.app.state.native_publication_review_service.preview(
            actor, workspace_id, publication_id
        )
    )


@router.post(
    "/{workspace_id}/{publication_id}/review",
    response_model=TypedApiResponse[NativePublicationReviewReceipt],
)
def decide(
    workspace_id: Identifier,
    publication_id: Identifier,
    body: ReviewNativePublicationCommand,
    request: Request,
    actor: Operator,
):
    if (body.workspace_id, body.publication_id) != (workspace_id, publication_id):
        raise DomainError(
            "NATIVE_PUBLICATION_REVIEW_CONFLICT", "Review source differs from the URL.", 409
        )
    return TypedApiResponse(
        data=request.app.state.native_publication_review_service.decide(actor, body)
    )

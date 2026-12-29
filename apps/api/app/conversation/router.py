from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.core.errors import DomainError
from app.models.conversation import (
    ApproveHomeScreen,
    ConversationId,
    ConversationSummary,
    ConversationView,
    HomeScreenPlan,
    QualifiedConversationRoute,
    QualifiedConversationTurn,
    SendConversationTurn,
)
from app.models.domain import TypedApiResponse
from app.provider_configuration.router import configuration_actor, require_local_operator_origin


def local_privacy(request: Request, response: Response):
    try:
        require_local_operator_origin(request)
    except DomainError:
        raise DomainError(
            "CHAT_LOCAL_OPERATOR_REQUIRED", "Open Jarvis Home on the local operator origin.", 403
        ) from None
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/conversations", dependencies=[Depends(local_privacy)], tags=["Home conversations"]
)


@router.get("", response_model=TypedApiResponse[list[ConversationSummary]])
def list_conversations(request: Request):
    return TypedApiResponse(data=request.app.state.conversation_service.repository.list())


@router.get("/qualified-route", response_model=TypedApiResponse[QualifiedConversationRoute])
def qualified_route(request: Request, actor: Annotated[object, Depends(configuration_actor)]):
    """Read only the current choice. Never transmit text or reserve model capacity."""
    from app.conversation.qualified import available_route

    return TypedApiResponse(data=available_route(request.app.state, actor))


@router.get("/qualified-screen", response_model=TypedApiResponse[HomeScreenPlan])
def preview_home_screen(request: Request, actor: Annotated[object, Depends(configuration_actor)]):
    """Return the exact synthetic challenge without spending a request."""
    from app.conversation.screen import preview

    return TypedApiResponse(data=preview(request.app.state, actor))


@router.post("/qualified-screen", response_model=TypedApiResponse[HomeScreenPlan])
async def run_home_screen(
    body: ApproveHomeScreen,
    request: Request,
    actor: Annotated[object, Depends(configuration_actor)],
):
    from app.conversation.screen import run

    return TypedApiResponse(data=await run(request.app.state, actor, body))


@router.get("/{identifier}", response_model=TypedApiResponse[ConversationView])
def get_conversation(identifier: ConversationId, request: Request):
    return TypedApiResponse(data=request.app.state.conversation_service.repository.get(identifier))


@router.post("/turns", response_model=TypedApiResponse[ConversationView])
async def send_turn(body: SendConversationTurn, request: Request):
    return TypedApiResponse(data=await request.app.state.conversation_service.send(body))


@router.post("/qualified-turns", response_model=TypedApiResponse[ConversationView])
async def send_qualified_turn(
    body: QualifiedConversationTurn,
    request: Request,
    actor: Annotated[object, Depends(configuration_actor)],
):
    from app.conversation.qualified import send

    return TypedApiResponse(data=await send(request.app.state, actor, body))

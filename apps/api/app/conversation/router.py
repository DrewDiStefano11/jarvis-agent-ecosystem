import asyncio
from contextlib import suppress
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response

from app.core.errors import DomainError
from app.models.conversation import (
    ApproveHomeScreen,
    ConversationDocuments,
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


@router.put("/{identifier}/documents", response_model=TypedApiResponse[ConversationView])
def set_documents(identifier: ConversationId, body: ConversationDocuments, request: Request):
    return TypedApiResponse(
        data=request.app.state.conversation_service.repository.set_documents(identifier, body)
    )


@router.post("/turns", response_model=TypedApiResponse[ConversationView])
async def send_turn(body: SendConversationTurn, request: Request):
    service = request.app.state.conversation_service
    # An omitted expectation may use saved links. An observed empty set
    # either stays text-only or fails the repository's stale-link check.
    if not body.documents and (body.conversationId is None or body.expectedDocumentIds == []):
        return TypedApiResponse(data=await service.send(body))
    task = asyncio.create_task(service.send(body))
    # FastAPI has already consumed the body. The remaining ASGI message is
    # the connection closing, including a cancellation from the composer.
    disconnect = asyncio.create_task(request.receive())
    try:
        await asyncio.wait((task, disconnect), return_when=asyncio.FIRST_COMPLETED)
        if not task.done() and disconnect.result()["type"] == "http.disconnect":
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
            return Response(status_code=499)
        return TypedApiResponse(data=await task)
    finally:
        disconnect.cancel()
        if not task.done():
            task.cancel()
        with suppress(asyncio.CancelledError):
            await disconnect


@router.post("/qualified-turns", response_model=TypedApiResponse[ConversationView])
async def send_qualified_turn(
    body: QualifiedConversationTurn,
    request: Request,
    actor: Annotated[object, Depends(configuration_actor)],
):
    from app.conversation.qualified import send

    return TypedApiResponse(data=await send(request.app.state, actor, body))

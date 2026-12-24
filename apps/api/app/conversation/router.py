from fastapi import APIRouter, Depends, Request, Response

from app.core.errors import DomainError
from app.models.conversation import (
    ConversationId,
    ConversationSummary,
    ConversationView,
    SendConversationTurn,
)
from app.models.domain import TypedApiResponse
from app.provider_configuration.router import require_local_operator_origin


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


@router.get("/{identifier}", response_model=TypedApiResponse[ConversationView])
def get_conversation(identifier: ConversationId, request: Request):
    return TypedApiResponse(data=request.app.state.conversation_service.repository.get(identifier))


@router.post("/turns", response_model=TypedApiResponse[ConversationView])
async def send_turn(body: SendConversationTurn, request: Request):
    return TypedApiResponse(data=await request.app.state.conversation_service.send(body))

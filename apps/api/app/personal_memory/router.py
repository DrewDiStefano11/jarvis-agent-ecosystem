from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request, Response

from app.core.errors import DomainError
from app.models.context import ReviewedArtifactReference
from app.models.conversation import ConversationId
from app.models.domain import TypedApiResponse
from app.models.personal_memory import (
    AcceptedWorkQuestion,
    AcceptedWorkReply,
    AcceptedWorkSelection,
    AcceptedWorkState,
    ConversationMatch,
    ConversationMemoryControls,
    ConversationSearchQuery,
    MemoryControls,
    MemoryCorrection,
    MemoryDraft,
    MemoryMutation,
    MemoryQuery,
    MemoryRecord,
    RecallPreview,
    SavedAcceptedWorkSelection,
    SavedConversationSummary,
)
from app.personal_memory.accepted_work import HomeAcceptedWork
from app.personal_memory.repository import PersonalMemoryRepository
from app.personal_memory.summaries import ConversationSummaries
from app.provider_configuration.router import require_local_operator_origin
from app.result_review.router import actor as result_actor


def local_privacy(request: Request, response: Response):
    try:
        require_local_operator_origin(request)
    except DomainError:
        raise DomainError(
            "MEMORY_LOCAL_OPERATOR_REQUIRED", "Open Personal memory on the local dashboard.", 403
        ) from None
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/personal-memory",
    tags=["Personal memory"],
    dependencies=[Depends(local_privacy)],
)


def repository(request: Request) -> PersonalMemoryRepository:
    return PersonalMemoryRepository(request.app.state.task_leases)


Repository = Annotated[PersonalMemoryRepository, Depends(repository)]


@router.post("/search", response_model=TypedApiResponse[list[MemoryRecord]])
def search(filters: MemoryQuery, store: Repository):
    return TypedApiResponse(data=store.search(filters))


@router.post("", status_code=201, response_model=TypedApiResponse[MemoryRecord])
def create(body: MemoryDraft, store: Repository):
    return TypedApiResponse(data=store.create(body))


@router.post("/recall-preview", response_model=TypedApiResponse[list[MemoryRecord]])
def preview(body: RecallPreview, store: Repository):
    return TypedApiResponse(
        data=store.recall(body.query, conversation_id=body.conversationId, character_budget=1600)
    )


@router.get("/controls", response_model=TypedApiResponse[MemoryControls])
def get_controls(store: Repository):
    return TypedApiResponse(data=store.controls())


@router.put("/controls", response_model=TypedApiResponse[MemoryControls])
def put_controls(body: MemoryControls, store: Repository):
    return TypedApiResponse(data=store.set_controls(body))


@router.post("/conversations/search", response_model=TypedApiResponse[list[ConversationMatch]])
def search_conversations(filters: ConversationSearchQuery, store: Repository):
    return TypedApiResponse(data=store.search_conversations(filters))


@router.get(
    "/conversations/{identifier}", response_model=TypedApiResponse[ConversationMemoryControls]
)
def conversation_controls(identifier: ConversationId, store: Repository):
    return TypedApiResponse(data=store.controls(identifier))


@router.put(
    "/conversations/{identifier}", response_model=TypedApiResponse[ConversationMemoryControls]
)
def put_conversation_controls(
    identifier: ConversationId, body: ConversationMemoryControls, store: Repository
):
    return TypedApiResponse(data=store.set_controls(body, identifier))


@router.get(
    "/conversations/{identifier}/summary",
    response_model=TypedApiResponse[SavedConversationSummary | None],
)
def get_summary(identifier: ConversationId, store: Repository):
    return TypedApiResponse(data=ConversationSummaries(store.leases).get(identifier))


@router.post(
    "/conversations/{identifier}/summary",
    response_model=TypedApiResponse[SavedConversationSummary],
)
def save_summary(identifier: ConversationId, store: Repository):
    return TypedApiResponse(data=ConversationSummaries(store.leases).save(identifier))


@router.delete("/conversations/{identifier}/summary", response_model=TypedApiResponse[None])
def delete_summary(identifier: ConversationId, store: Repository):
    ConversationSummaries(store.leases).delete(identifier)
    return TypedApiResponse(data=None)


@router.post(
    "/conversations/{identifier}/accepted-work",
    response_model=TypedApiResponse[list[ReviewedArtifactReference]],
)
def accepted_work(
    identifier: ConversationId, body: AcceptedWorkSelection, request: Request, store: Repository
):
    actor_id = result_actor(request)
    project_id = store.controls(identifier).projectId
    _, references = request.app.state.result_review_service.context_sources(
        actor_id, body.artifactIds, project_id=project_id
    )
    return TypedApiResponse(data=references)


@router.get(
    "/conversations/{identifier}/accepted-work",
    response_model=TypedApiResponse[AcceptedWorkState],
)
def get_saved_accepted_work(identifier: ConversationId, request: Request):
    actor_id = result_actor(request)
    return TypedApiResponse(data=HomeAcceptedWork(request.app.state).get(identifier, actor_id))


@router.put(
    "/conversations/{identifier}/accepted-work",
    response_model=TypedApiResponse[AcceptedWorkState],
)
def save_accepted_work(
    identifier: ConversationId, body: SavedAcceptedWorkSelection, request: Request
):
    actor_id = result_actor(request)
    return TypedApiResponse(
        data=HomeAcceptedWork(request.app.state).save(identifier, actor_id, body.artifactIds)
    )


@router.post(
    "/conversations/{identifier}/accepted-work/answer",
    response_model=TypedApiResponse[AcceptedWorkReply],
)
async def answer_from_accepted_work(
    identifier: ConversationId, body: AcceptedWorkQuestion, request: Request
):
    actor_id = result_actor(request)
    return TypedApiResponse(
        data=await HomeAcceptedWork(request.app.state).answer(identifier, actor_id, body)
    )


@router.get("/{identifier}", response_model=TypedApiResponse[MemoryRecord])
def get(identifier: UUID, store: Repository):
    return TypedApiResponse(data=store.get(identifier))


@router.post("/{identifier}/approve", response_model=TypedApiResponse[MemoryRecord])
def approve(identifier: UUID, body: MemoryMutation, store: Repository):
    return TypedApiResponse(data=store.approve(identifier, body))


@router.patch("/{identifier}", response_model=TypedApiResponse[MemoryRecord])
def correct(identifier: UUID, body: MemoryCorrection, store: Repository):
    return TypedApiResponse(data=store.correct(identifier, body))


@router.delete("/{identifier}", response_model=TypedApiResponse[None])
def delete(identifier: UUID, store: Repository, revision: Annotated[int, Query(ge=1)]):
    store.delete(identifier, revision)
    return TypedApiResponse(data=None)

from fastapi import APIRouter, Request

from app.decomposition.service import DecompositionService
from app.models.decomposition import DecompositionRecord, DecompositionRequest
from app.models.domain import TypedApiResponse

router = APIRouter(prefix="/api/tasks/{task_id}/decomposition", tags=["planned work"])


def service(request: Request):
    return DecompositionService(
        request.app.state.repository,
        request.app.state.identity_service,
        request.app.state.model_router,
        settings=request.app.state.settings,
        context_access=request.app.state.frozen_context_access,
    )


def principal(request):
    actor_id = request.headers.get("x-jarvis-actor-id")
    return (
        request.app.state.agent_runtime_service.authenticate_actor(actor_id).actor_id
        if actor_id is not None
        else None
    )


@router.get("", response_model=TypedApiResponse[DecompositionRecord | None])
def current(task_id: str, request: Request):
    return TypedApiResponse(data=service(request).current(task_id, actor_id=principal(request)))


@router.get("/history", response_model=TypedApiResponse[list[DecompositionRecord]])
def history(task_id: str, request: Request):
    instance = service(request)
    instance.tasks.get_task_durable(task_id)
    from app.context.access import authorize_frozen_context

    records = instance.repository.history(task_id)
    actor_id = principal(request)
    for record in records:
        authorize_frozen_context(
            instance.context_access, actor_id, instance._context(task_id, record.contextAssemblyId)
        )
    return TypedApiResponse(data=records)


@router.post("", response_model=TypedApiResponse[DecompositionRecord])
@router.post("/rebuild", response_model=TypedApiResponse[DecompositionRecord])
async def prepare(task_id: str, body: DecompositionRequest, request: Request):
    actor_id = principal(request)
    result = await service(request).prepare(task_id, body.contextAssemblyId, actor_id=actor_id)
    await request.app.state.broker.dispatch_pending()
    return TypedApiResponse(data=result)

from fastapi import APIRouter, Request

from app.models.coordination import CoordinationRecord
from app.models.domain import TypedApiResponse

router = APIRouter(prefix="/api/tasks/{task_id}/coordination", tags=["coordination"])


@router.get("", response_model=TypedApiResponse[CoordinationRecord | None])
def current(task_id: str, request: Request):
    request.app.state.repository.get_task_durable(task_id)
    service = request.app.state.coordinator_service
    record = service.repository.current(task_id)
    if record is not None:
        actor_id = request.headers.get("x-jarvis-actor-id")
        if actor_id is not None:
            actor_id = request.app.state.agent_runtime_service.authenticate_actor(actor_id).actor_id
        service.decomposition.current(task_id, actor_id=actor_id)
    return TypedApiResponse(data=record)

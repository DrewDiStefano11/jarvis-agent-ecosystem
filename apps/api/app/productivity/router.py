from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response

from app.core.errors import DomainError
from app.models.domain import TypedApiResponse
from app.models.productivity import (
    CreateReminder,
    EditReminder,
    Reminder,
    ReminderAction,
    ReminderList,
)
from app.provider_configuration.router import require_local_operator_origin


def local_operator(request: Request, response: Response) -> None:
    try:
        require_local_operator_origin(request)
    except DomainError:
        raise DomainError(
            "PRODUCTIVITY_LOCAL_OPERATOR_REQUIRED", "Open Inbox on the local operator origin.", 403
        ) from None
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(
    prefix="/api/reminders", dependencies=[Depends(local_operator)], tags=["Personal reminders"]
)


@router.get("", response_model=TypedApiResponse[ReminderList])
def list_reminders(request: Request):
    return TypedApiResponse(data=request.app.state.reminders.listing())


@router.post("", response_model=TypedApiResponse[Reminder], status_code=201)
def create_reminder(body: CreateReminder, request: Request):
    return TypedApiResponse(data=request.app.state.reminders.create(body))


@router.put("/{identifier}", response_model=TypedApiResponse[Reminder])
def edit_reminder(identifier: UUID, body: EditReminder, request: Request):
    return TypedApiResponse(data=request.app.state.reminders.change(identifier, body))


@router.post("/{identifier}/actions", response_model=TypedApiResponse[Reminder])
def act_on_reminder(identifier: UUID, body: ReminderAction, request: Request):
    return TypedApiResponse(data=request.app.state.reminders.change(identifier, body))

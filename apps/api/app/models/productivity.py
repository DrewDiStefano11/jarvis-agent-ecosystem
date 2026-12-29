from datetime import datetime
from typing import Literal
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field, NaiveDatetime, field_validator

from app.models.domain import ContractModel, RequestContractModel

Recurrence = Literal["once", "daily", "weekly"]
ReminderKind = Literal["reminder", "commitment", "deadline", "follow_up"]
ReminderState = Literal["active", "paused", "completed", "dismissed", "cancelled"]


class ReminderDetails(RequestContractModel):
    title: str = Field(min_length=1, max_length=200)
    kind: ReminderKind = "reminder"
    localTime: NaiveDatetime
    timeZone: str = Field(min_length=1, max_length=100)
    recurrence: Recurrence = "once"
    taskId: str | None = Field(default=None, min_length=1, max_length=80)
    projectId: str | None = Field(default=None, min_length=1, max_length=120)

    @field_validator("title")
    @classmethod
    def clean_title(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Enter a reminder title.")
        return value.strip()

    @field_validator("localTime")
    @classmethod
    def bound_time(cls, value: datetime) -> datetime:
        if not 1970 <= value.year <= 9998:
            raise ValueError("Choose a date between 1970 and 9998.")
        return value


class ReminderInput(ReminderDetails):
    @field_validator("timeZone")
    @classmethod
    def valid_zone(cls, value: str) -> str:
        if value in {"Factory", "localtime", "posixrules"} or value.startswith(
            ("posix/", "right/")
        ):
            raise ValueError("Choose a valid IANA time zone.")
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Choose a valid IANA time zone.") from None
        return value


class CreateReminder(ReminderInput):
    id: UUID


class EditReminder(ReminderInput):
    version: int = Field(ge=1)


class ReminderAction(RequestContractModel):
    version: int = Field(ge=1)
    action: Literal["complete", "dismiss", "snooze", "pause", "resume", "cancel"]
    snoozeMinutes: int = Field(default=60, ge=1, le=10080)


class Reminder(ReminderDetails):
    id: UUID
    version: int
    state: ReminderState
    dueAt: datetime
    snoozedUntil: datetime | None


class ReminderList(ContractModel):
    asOf: datetime
    items: list[Reminder]

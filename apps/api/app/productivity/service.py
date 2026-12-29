from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.exc import StaleDataError

from app.core.errors import DomainError
from app.db.models import TaskRow
from app.models.productivity import (
    CreateReminder,
    EditReminder,
    Reminder,
    ReminderAction,
    ReminderInput,
    ReminderList,
)
from app.productivity.repository import ReminderRow, known_project


def wall_time_utc(local_time: datetime, zone: ZoneInfo) -> datetime:
    # An ambiguous time uses the earlier instant. A spring gap shifts forward by
    # the gap, while the saved wall time still anchors later occurrences.
    return local_time.replace(tzinfo=zone, fold=0).astimezone(UTC)


def next_due(reminder: Reminder, now: datetime) -> datetime:
    zone = ZoneInfo(reminder.timeZone)
    step = 1 if reminder.recurrence == "daily" else 7
    anchor = reminder.localTime
    # Advance at least one occurrence, even if the user completes early.
    elapsed = max(now, reminder.dueAt).astimezone(zone).date() - anchor.date()
    index = max(0, elapsed.days // step)
    candidate = wall_time_utc(anchor + timedelta(days=index * step), zone)
    if candidate <= max(now, reminder.dueAt) or candidate < wall_time_utc(anchor, zone):
        candidate = wall_time_utc(anchor + timedelta(days=(index + 1) * step), zone)
    # A date skipped by a zone change can map onto the next day's instant.
    if candidate <= now or candidate <= reminder.dueAt:
        candidate = wall_time_utc(anchor + timedelta(days=(index + 2) * step), zone)
    return candidate


def view(row: ReminderRow) -> Reminder:
    return Reminder(
        **row.details,
        id=row.id,
        version=row.version,
        state=row.state,
        dueAt=row.due_at.replace(tzinfo=UTC),
        snoozedUntil=row.snoozed_until.replace(tzinfo=UTC) if row.snoozed_until else None,
    )


def conflict() -> DomainError:
    return DomainError("REMINDER_CHANGED", "Refresh reminders to see the latest changes.", 409)


class ReminderService:
    def __init__(self, sessions, clock=lambda: datetime.now(UTC)):
        self.sessions = sessions
        self.clock = clock

    def listing(self) -> ReminderList:
        with self.sessions() as session:
            rows = session.scalars(select(ReminderRow).order_by(ReminderRow.due_at, ReminderRow.id))
            return ReminderList(asOf=self.clock(), items=[view(row) for row in rows])

    def _details(self, session, body: ReminderInput) -> dict:
        details = ReminderInput.model_validate(
            body.model_dump(include=set(ReminderInput.model_fields))
        )
        if details.taskId:
            task = session.get(TaskRow, details.taskId)
            if not task:
                raise DomainError("REMINDER_TASK_NOT_FOUND", "The linked task is unavailable.", 404)
            if details.projectId and details.projectId != task.project_id:
                raise DomainError(
                    "REMINDER_PROJECT_MISMATCH", "Choose the linked task's project.", 422
                )
            details.projectId = task.project_id
        elif details.projectId and not known_project(session, details.projectId):
            raise DomainError(
                "REMINDER_PROJECT_NOT_FOUND", "The linked project is unavailable.", 404
            )
        return details.model_dump(mode="json")

    def create(self, body: CreateReminder) -> Reminder:
        try:
            with self.sessions.begin() as session:
                details = self._details(session, body)
                row = session.get(ReminderRow, str(body.id))
                if row:
                    if row.version == 1 and row.details == details:
                        return view(row)
                    raise conflict()
                row = ReminderRow(
                    id=str(body.id),
                    state="active",
                    details=details,
                    due_at=wall_time_utc(body.localTime, ZoneInfo(body.timeZone)),
                )
                session.add(row)
                session.flush()
                return view(row)
        except IntegrityError:
            raise conflict() from None

    def change(self, identifier, body: EditReminder | ReminderAction) -> Reminder:
        try:
            with self.sessions.begin() as session:
                row = session.get(ReminderRow, str(identifier))
                if not row:
                    raise DomainError("REMINDER_NOT_FOUND", "The reminder is unavailable.", 404)
                if row.version != body.version or row.state not in {"active", "paused"}:
                    raise conflict()
                if isinstance(body, EditReminder):
                    details = self._details(session, body)
                    schedule_changed = any(
                        details[key] != row.details[key]
                        for key in ("localTime", "timeZone", "recurrence")
                    )
                    row.details = details
                    if row.state == "paused" and body.recurrence == "once":
                        row.state = "active"
                    if schedule_changed:
                        row.due_at = wall_time_utc(body.localTime, ZoneInfo(body.timeZone))
                        row.snoozed_until = None
                else:
                    self._act(row, body)
                session.flush()
                return view(row)
        except StaleDataError:
            raise conflict() from None

    def _act(self, row: ReminderRow, body: ReminderAction) -> None:
        reminder = view(row)
        action = body.action
        now = self.clock()
        if action == "cancel":
            row.state = "cancelled"
        elif action == "resume" and row.state == "paused":
            row.state = "active"
        elif row.state == "paused":
            raise conflict()
        elif action == "pause" and reminder.recurrence != "once":
            row.state = "paused"
        elif action == "snooze" and (reminder.snoozedUntil or reminder.dueAt) <= now:
            row.snoozed_until = now + timedelta(minutes=body.snoozeMinutes)
            return
        elif action in {"complete", "dismiss"}:
            if reminder.recurrence == "once":
                row.state = "completed" if action == "complete" else "dismissed"
            else:
                row.due_at = next_due(reminder, now)
        else:
            raise conflict()
        row.snoozed_until = None

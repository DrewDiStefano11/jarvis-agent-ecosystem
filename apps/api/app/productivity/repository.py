from datetime import datetime

from sqlalchemy import JSON, DateTime, Integer, String, select
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base
from app.db.models import TaskRow


class ReminderRow(Base):
    __tablename__ = "personal_reminders"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    state: Mapped[str] = mapped_column(String(12))
    due_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    snoozed_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    details: Mapped[dict] = mapped_column(JSON)

    __mapper_args__ = {"version_id_col": version}


def known_project(session, project_id: str) -> bool:
    return (
        session.scalar(select(TaskRow.id).where(TaskRow.project_id == project_id).limit(1))
        is not None
    )

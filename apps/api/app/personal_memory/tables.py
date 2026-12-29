from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class MemoryRow(Base):
    __tablename__ = "personal_memories"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    normalized_text: Mapped[str] = mapped_column(Text)
    topic: Mapped[str | None] = mapped_column(String(100))
    normalized_topic: Mapped[str | None] = mapped_column(String(200))
    project_id: Mapped[str | None] = mapped_column(String(80))
    category: Mapped[str] = mapped_column(String(20))
    source: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(12))
    active_key: Mapped[str | None] = mapped_column(String(64), unique=True)
    conversation_id: Mapped[str | None] = mapped_column(ForeignKey("workspace_conversations.id"))
    turn_id: Mapped[str | None] = mapped_column(ForeignKey("home_conversation_turns.id"))
    supersedes_id: Mapped[str | None] = mapped_column(ForeignKey("personal_memories.id"))
    revision: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_personal_memory_scope", "status", "project_id", "category", "updated_at"),
    )


class WorkspaceMemoryRow(Base):
    __tablename__ = "workspace_memory_controls"

    id: Mapped[int] = mapped_column(primary_key=True)
    recall_enabled: Mapped[bool] = mapped_column(Boolean)


class ConversationMemoryRow(Base):
    __tablename__ = "conversation_memory_controls"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("workspace_conversations.id"), primary_key=True
    )
    project_id: Mapped[str | None] = mapped_column(String(80), index=True)
    recall_enabled: Mapped[bool] = mapped_column(Boolean)


class ConversationSummaryRow(Base):
    __tablename__ = "personal_conversation_summaries"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("workspace_conversations.id"), primary_key=True
    )
    completed_turns: Mapped[int]
    excerpts: Mapped[list] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AcceptedWorkRow(Base):
    __tablename__ = "home_accepted_work_selections"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("workspace_conversations.id"), primary_key=True
    )
    actor_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    project_id: Mapped[str | None] = mapped_column(String(80))
    references: Mapped[list] = mapped_column(JSON)

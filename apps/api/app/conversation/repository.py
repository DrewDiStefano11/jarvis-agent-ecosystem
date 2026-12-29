from datetime import UTC, datetime, timedelta

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func, select
from sqlalchemy.orm import Mapped, mapped_column

from app.core.errors import DomainError
from app.db.base import Base
from app.goals.repository import ConversationRow
from app.models.conversation import ConversationSummary, ConversationTurn, ConversationView

_HISTORY = 40
_TURN_DEADLINE = timedelta(seconds=100)


class ConversationTurnRow(Base):
    __tablename__ = "home_conversation_turns"
    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("workspace_conversations.id"))
    text: Mapped[str] = mapped_column(Text)
    reply: Mapped[str | None] = mapped_column(Text)
    model: Mapped[str | None] = mapped_column(String(200))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    observed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String(12))
    __table_args__ = (
        Index("ix_home_turn_conversation", "conversation_id", "state", "started_at", "id"),
    )


def _utc(value):
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


def _turns(conversation_id):
    return select(ConversationTurnRow).where(
        ConversationTurnRow.conversation_id == conversation_id,
        ConversationTurnRow.state == "completed",
    )


class ConversationRepository:
    def __init__(self, leases):
        self.leases = leases

    def list(self):
        with self.leases.session_factory() as session:
            recent = (
                select(
                    ConversationTurnRow.conversation_id,
                    func.max(ConversationTurnRow.started_at).label("updated"),
                )
                .where(ConversationTurnRow.state == "completed")
                .group_by(ConversationTurnRow.conversation_id)
                .subquery()
            )
            rows = session.execute(
                select(ConversationRow, recent.c.updated)
                .join(recent, recent.c.conversation_id == ConversationRow.id)
                .order_by(recent.c.updated.desc(), ConversationRow.id)
                .limit(50)
            )
            return [
                ConversationSummary(id=row.id, title=row.title, updatedAt=_utc(updated))
                for row, updated in rows
            ]

    @staticmethod
    def _view(session, conversation):
        query = _turns(conversation.id)
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        rows = session.scalars(
            query.order_by(
                ConversationTurnRow.started_at.desc(), ConversationTurnRow.id.desc()
            ).limit(_HISTORY)
        ).all()
        return ConversationView(
            id=conversation.id,
            title=conversation.title,
            updatedAt=_utc(rows[0].started_at if rows else conversation.created_at),
            completedTurns=total,
            historyTruncated=total > len(rows),
            turns=[
                ConversationTurn(
                    id=row.id,
                    text=row.text,
                    reply=row.reply,
                    model=row.model,
                    observedAt=_utc(row.observed_at),
                )
                for row in reversed(rows)
            ],
        )

    @staticmethod
    def _conversation(session, identifier, *, lock=False):
        row = session.get(ConversationRow, identifier, with_for_update=lock)
        if row is None:
            raise DomainError("CHAT_NOT_FOUND", "This conversation is unavailable.", 404)
        return row

    def get(self, identifier):
        with self.leases.session_factory() as session:
            return self._view(session, self._conversation(session, identifier))

    def begin(self, turn, *, hosted_route=None):
        identifier = turn.conversationId or f"chat-{turn.requestId.hex}"
        now = datetime.now(UTC)
        key = str(turn.requestId)
        with self.leases._write() as session:
            existing = session.get(ConversationTurnRow, key)
            if turn.conversationId or existing:
                conversation = self._conversation(session, identifier, lock=True)
            else:
                conversation = ConversationRow(
                    id=identifier, title=" ".join(turn.text.split())[:160], created_at=now
                )
                session.add(conversation)
                session.flush()
            if existing:
                if (
                    hosted_route is not None or (existing.model or "").startswith("hosted://")
                ) and (existing.model != hosted_route):
                    raise DomainError("CHAT_REQUEST_CHANGED", "The selected route changed.", 409)
                if existing.text != turn.text or existing.conversation_id != identifier:
                    raise DomainError(
                        "CHAT_REQUEST_CHANGED", "Send changed text as a new request.", 409
                    )
                if existing.state == "completed":
                    return self._view(session, conversation), True
                if existing.state == "pending" and now - _utc(existing.started_at) < _TURN_DEADLINE:
                    raise DomainError(
                        "CHAT_BUSY", "Jarvis is still answering. Wait before trying again.", 409
                    )
                raise DomainError(
                    "CHAT_INTERRUPTED",
                    "The earlier response was interrupted. Send again to start a new response.",
                    409,
                )

            view = self._view(session, conversation)
            if view.completedTurns != turn.expectedTurns:
                raise DomainError(
                    "CHAT_HISTORY_CHANGED",
                    "The conversation changed. Reopen it before sending a follow-up.",
                    409,
                )
            pending = session.scalar(
                select(ConversationTurnRow.id)
                .where(
                    ConversationTurnRow.conversation_id == identifier,
                    ConversationTurnRow.state == "pending",
                    ConversationTurnRow.started_at > now - _TURN_DEADLINE,
                )
                .limit(1)
            )
            if pending:
                raise DomainError(
                    "CHAT_BUSY", "Jarvis is still answering in this conversation.", 409
                )
            session.add(
                ConversationTurnRow(
                    id=key,
                    conversation_id=identifier,
                    text=turn.text,
                    started_at=now,
                    state="pending",
                    model=hosted_route,
                )
            )
            return view, False

    def finish(
        self,
        key,
        conversation_id,
        *,
        reply=None,
        model=None,
        observed_at=None,
        before_complete=None,
    ):
        with self.leases._write() as session:
            conversation = self._conversation(session, conversation_id, lock=True)
            row = session.get(ConversationTurnRow, key)
            if row is None or row.conversation_id != conversation_id or row.state != "pending":
                if reply is None:
                    return None
                raise DomainError(
                    "CHAT_INTERRUPTED", "The original request is no longer pending.", 409
                )
            if reply is not None and (row.model or "").startswith("hosted://"):
                # The capacity slot has been released and acquiring this
                # writer may have waited behind a change of authority.
                if model != row.model or before_complete is None or before_complete() is not True:
                    raise DomainError(
                        "CHAT_QUALIFIED_UNAVAILABLE", "The approved chat route is unavailable.", 503
                    )
            if reply is not None and datetime.now(UTC) - _utc(row.started_at) >= _TURN_DEADLINE:
                raise DomainError(
                    "CHAT_INTERRUPTED",
                    "The response deadline expired. Send again to try another response.",
                    409,
                )
            row.state = "completed" if reply is not None else "failed"
            row.reply, row.model, row.observed_at = reply, model or row.model, observed_at
            session.flush()
            return self._view(session, conversation) if reply is not None else None

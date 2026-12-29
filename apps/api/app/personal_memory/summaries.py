"""Persist attributed conversation excerpts without calling an inference provider."""

from datetime import UTC, datetime

from sqlalchemy import func, select

from app.conversation.repository import ConversationTurnRow
from app.core.errors import DomainError
from app.goals.repository import ConversationRow
from app.models.personal_memory import SavedConversationSummary
from app.personal_memory.repository import utc
from app.personal_memory.tables import ConversationSummaryRow

_MAX_TURNS = 6
_EXCERPT_CHARS = 120


def _excerpt(value):
    text = " ".join(value.split())
    return text if len(text) <= _EXCERPT_CHARS else text[: _EXCERPT_CHARS - 1] + "…"


class ConversationSummaries:
    def __init__(self, leases):
        self.leases = leases

    @staticmethod
    def _completed(identifier):
        return select(ConversationTurnRow).where(
            ConversationTurnRow.conversation_id == identifier,
            ConversationTurnRow.state == "completed",
        )

    @staticmethod
    def _count(session, query):
        return session.scalar(select(func.count()).select_from(query.subquery()))

    @staticmethod
    def _view(row, total):
        return SavedConversationSummary(
            conversationId=row.conversation_id,
            updatedAt=utc(row.updated_at),
            completedTurns=row.completed_turns,
            stale=total != row.completed_turns,
            excerpts=row.excerpts,
        )

    def get(self, identifier):
        with self.leases.session_factory() as session:
            row = session.get(ConversationSummaryRow, identifier)
            return (
                self._view(row, self._count(session, self._completed(identifier))) if row else None
            )

    def save(self, identifier):
        turn = ConversationTurnRow
        with self.leases._write() as session:
            # Conversation completion uses the same row lock, keeping the saved
            # count and the selected excerpts on the same conversation version.
            if session.get(ConversationRow, identifier, with_for_update=True) is None:
                raise DomainError("CHAT_NOT_FOUND", "This conversation is unavailable.", 404)
            query = self._completed(identifier)
            count = self._count(session, query)
            if not count:
                raise DomainError("CHAT_NOT_FOUND", "This conversation is unavailable.", 404)
            rows = session.scalars(
                query.order_by(turn.started_at.desc(), turn.id.desc()).limit(_MAX_TURNS)
            ).all()
            summary = session.get(ConversationSummaryRow, identifier)
            if summary is None:
                summary = ConversationSummaryRow(conversation_id=identifier)
                session.add(summary)
            summary.completed_turns = count
            summary.updated_at = datetime.now(UTC)
            summary.excerpts = [
                {
                    "turnId": row.id,
                    "userExcerpt": _excerpt(row.text),
                    "assistantExcerpt": _excerpt(row.reply),
                }
                for row in reversed(rows)
            ]
            return self._view(summary, count)

    def delete(self, identifier):
        with self.leases._write() as session:
            session.get(ConversationRow, identifier, with_for_update=True)
            row = session.get(ConversationSummaryRow, identifier)
            if row:
                session.delete(row)

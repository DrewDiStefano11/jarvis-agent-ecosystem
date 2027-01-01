"""Local workspace memory with explicit scope, provenance and revision checks."""

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from hashlib import sha256
from unicodedata import normalize
from uuid import uuid4

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import aliased

from app.conversation.repository import VISIBLE_TURN_STATES, ConversationTurnRow
from app.core.errors import DomainError
from app.goals.repository import ConversationRow
from app.models.personal_memory import (
    ConversationMatch,
    ConversationMemoryControls,
    MemoryCategory,
    MemoryControls,
    MemoryDraft,
    MemoryQuery,
    MemoryRecord,
)
from app.personal_memory.mem0_recall import MEM0_CANDIDATE_LIMIT, Mem0Recall
from app.personal_memory.semantic import CANDIDATE_LIMIT, MIN_SIMILARITY, LocalMemoryEmbeddings
from app.personal_memory.tables import ConversationMemoryRow, MemoryRow, WorkspaceMemoryRow


def normalized(text: str | None) -> str:
    return " ".join(normalize("NFKC", text or "").casefold().split())


def keywords(query):
    return tuple(dict.fromkeys(re.findall(r"[^\W_]+", normalized(query))))[:8]


def word_tokens(text: str | None) -> str:
    return " " + " ".join(re.findall(r"[^\W_]+", text or "")) + " "


def utc(value):
    return value.replace(tzinfo=UTC) if value and value.tzinfo is None else value


def active(now, row=MemoryRow):
    return or_(row.expires_at.is_(None), row.expires_at > now)


def record(row):
    return MemoryRecord(
        id=row.id,
        text=row.text,
        topic=row.topic,
        projectId=row.project_id,
        category=row.category,
        source=row.source,
        status=row.status,
        conversationId=row.conversation_id,
        turnId=row.turn_id,
        supersedesId=row.supersedes_id,
        revision=row.revision,
        createdAt=utc(row.created_at),
        updatedAt=utc(row.updated_at),
        expiresAt=utc(row.expires_at),
    )


def matching(columns, terms):
    matches = [
        or_(*(column.contains(term, autoescape=True) for column in columns)) for term in terms
    ]
    # Match count ranks relevance ahead of recency. Callers handle an empty term list.
    return or_(*matches), sum(case((match, 1), else_=0) for match in matches)


class PersonalMemoryRepository:
    def __init__(
        self,
        leases,
        *,
        embeddings: LocalMemoryEmbeddings | None = None,
        framework: Mem0Recall | None = None,
    ):
        self.leases = leases
        self.embeddings = embeddings
        self.framework = framework

    @staticmethod
    def _workspace(session, *, lock=False):
        # The seeded singleton serializes memory writes across API processes.
        return session.get(WorkspaceMemoryRow, 1, with_for_update=lock)

    @staticmethod
    def _conversation(session, identifier):
        if not session.scalar(
            select(ConversationTurnRow.id)
            .where(
                ConversationTurnRow.conversation_id == identifier,
                ConversationTurnRow.state.in_(VISIBLE_TURN_STATES),
            )
            .limit(1)
        ):
            raise DomainError("CHAT_NOT_FOUND", "This conversation is unavailable.", 404)

    @staticmethod
    def _conversation_controls(session, identifier):
        row = session.get(ConversationMemoryRow, identifier) if identifier else None
        if row:
            return ConversationMemoryControls(
                projectId=row.project_id, recallEnabled=row.recall_enabled
            )
        return ConversationMemoryControls(recallEnabled=True)

    def controls(self, identifier=None):
        with self.leases.session_factory() as session:
            if identifier is not None:
                self._conversation(session, identifier)
                return self._conversation_controls(session, identifier)
            return MemoryControls(recallEnabled=self._workspace(session).recall_enabled)

    def set_controls(self, body, identifier=None):
        with self.leases._write() as session:
            workspace = self._workspace(session, lock=True)
            if identifier is None:
                workspace.recall_enabled = body.recallEnabled
                return body
            self._conversation(session, identifier)
            session.get(ConversationRow, identifier, with_for_update=True)
            row = session.get(ConversationMemoryRow, identifier)
            if row is None:
                row = ConversationMemoryRow(conversation_id=identifier)
                session.add(row)
            if row.project_id != body.projectId and session.scalar(
                select(MemoryRow.id)
                .where(
                    MemoryRow.conversation_id == identifier,
                    MemoryRow.status != "deleted",
                )
                .limit(1)
            ):
                raise DomainError(
                    "MEMORY_SOURCE_SCOPE",
                    "Remove memories citing this conversation before changing its project.",
                    409,
                )
            row.project_id = body.projectId
            row.recall_enabled = body.recallEnabled
            return body

    def _validate_source(self, session, draft):
        if draft.conversationId is None:
            return
        self._conversation(session, draft.conversationId)
        scope = self._conversation_controls(session, draft.conversationId)
        if scope.projectId != draft.projectId:
            raise DomainError(
                "MEMORY_SOURCE_SCOPE", "Use the same project as the source conversation.", 409
            )
        if draft.turnId is not None:
            turn = session.get(ConversationTurnRow, str(draft.turnId))
            if (
                turn is None
                or turn.conversation_id != draft.conversationId
                or turn.state != "completed"
            ):
                raise DomainError("MEMORY_SOURCE_NOT_FOUND", "The source turn is unavailable.", 404)

    @staticmethod
    def _check_expiry(expiry, now):
        if expiry and expiry <= now:
            raise DomainError("MEMORY_EXPIRY_INVALID", "Choose a future expiration date.", 422)

    @staticmethod
    def _make_row(draft, now, *, supersedes=None):
        return MemoryRow(
            id=str(uuid4()),
            text=draft.text,
            normalized_text=normalized(draft.text),
            topic=draft.topic,
            normalized_topic=normalized(draft.topic) if draft.topic else None,
            project_id=draft.projectId,
            category=draft.category,
            source=draft.source,
            status="active" if draft.source == "user_provided" or supersedes else "suggested",
            conversation_id=draft.conversationId,
            turn_id=str(draft.turnId) if draft.turnId else None,
            supersedes_id=supersedes,
            revision=1,
            created_at=now,
            updated_at=now,
            expires_at=draft.expiresAt.astimezone(UTC) if draft.expiresAt is not None else None,
        )

    @staticmethod
    def _activate(session, row, now):
        if not row.normalized_text:
            raise DomainError("MEMORY_TEXT_INVALID", "Enter memory text.", 422)
        key = sha256(
            json.dumps([row.project_id, row.category, row.normalized_text]).encode()
        ).hexdigest()
        duplicate = session.scalar(select(MemoryRow).where(MemoryRow.active_key == key))
        if duplicate:
            if duplicate.expires_at is None or utc(duplicate.expires_at) > now:
                raise DomainError("MEMORY_DUPLICATE", "This memory is already saved.", 409)
            duplicate.active_key = None
            session.flush()
        if row.normalized_topic and session.scalar(
            select(MemoryRow.id)
            .where(
                MemoryRow.id != row.id,
                MemoryRow.status == "active",
                MemoryRow.project_id == row.project_id,
                MemoryRow.category == row.category,
                MemoryRow.normalized_topic == row.normalized_topic,
                active(now),
            )
            .limit(1)
        ):
            raise DomainError(
                "MEMORY_CONTRADICTION",
                "A memory already covers this topic. Correct it directly.",
                409,
            )
        row.active_key = key
        row.status = "active"

    def create(self, body):
        now = datetime.now(UTC)
        self._check_expiry(body.expiresAt, now)
        with self.leases._write() as session:
            self._workspace(session, lock=True)
            self._validate_source(session, body)
            row = self._make_row(body, now)
            if row.status == "active":
                self._activate(session, row, now)
            session.add(row)
            return record(row)

    @staticmethod
    def _existing(session, identifier, revision=None):
        row = session.get(MemoryRow, str(identifier))
        if row is None or row.status == "deleted":
            raise DomainError("MEMORY_NOT_FOUND", "This memory is unavailable.", 404)
        if revision is not None and row.revision != revision:
            raise DomainError("MEMORY_CHANGED", "Reload the memory and try again.", 409)
        return row

    def get(self, identifier):
        with self.leases.session_factory() as session:
            return record(self._existing(session, identifier))

    def approve(self, identifier, body):
        now = datetime.now(UTC)
        with self.leases._write() as session:
            self._workspace(session, lock=True)
            row = self._existing(session, identifier, body.revision)
            if row.status != "suggested":
                raise DomainError("MEMORY_NOT_SUGGESTED", "Only suggestions can be approved.", 409)
            self._check_expiry(utc(row.expires_at), now)
            self._activate(session, row, now)
            row.revision += 1
            row.updated_at = now
            return record(row)

    def correct(self, identifier, body):
        now = datetime.now(UTC)
        self._check_expiry(body.expiresAt, now)
        with self.leases._write() as session:
            self._workspace(session, lock=True)
            old = self._existing(session, identifier, body.revision)
            if old.status != "active":
                raise DomainError("MEMORY_NOT_ACTIVE", "Only saved memories can be corrected.", 409)
            draft = MemoryDraft(
                text=body.text,
                category=old.category,
                topic=old.topic,
                projectId=old.project_id,
                conversationId=old.conversation_id,
                turnId=old.turn_id,
                expiresAt=body.expiresAt,
            )
            old.status = "superseded"
            old.active_key = None
            old.updated_at = now
            old.revision += 1
            session.flush()
            replacement = self._make_row(draft, now, supersedes=old.id)
            self._activate(session, replacement, now)
            session.add(replacement)
            return record(replacement)

    def delete(self, identifier, revision):
        with self.leases._write() as session:
            self._workspace(session, lock=True)
            row = self._existing(session, identifier, revision)
            # Keep the lineage identifier while erasing the deleted content and provenance.
            row.status = "deleted"
            row.text = row.normalized_text = ""
            row.topic = row.normalized_topic = row.active_key = None
            row.conversation_id = row.turn_id = row.project_id = None
            row.updated_at = datetime.now(UTC)
            row.revision += 1

    @staticmethod
    def _query(
        session,
        filters,
        *,
        include_global=False,
        exclude_category: MemoryCategory | None = None,
        whole_words=False,
    ):
        now = datetime.now(UTC)
        query = select(MemoryRow).where(MemoryRow.status == filters.status)
        if filters.status != "superseded":
            query = query.where(active(now))
        if filters.projectId is not None:
            scope = MemoryRow.project_id == filters.projectId
            query = query.where(
                or_(scope, MemoryRow.project_id.is_(None)) if include_global else scope
            )
            if include_global:
                # A current project value overrides a workspace default for the same topic.
                project = aliased(MemoryRow)
                override = (
                    select(project.id)
                    .where(
                        project.project_id == filters.projectId,
                        project.status == "active",
                        project.category == MemoryRow.category,
                        project.normalized_topic == MemoryRow.normalized_topic,
                        active(now, project),
                    )
                    .exists()
                )
                query = query.where(or_(scope, ~override))
        elif filters.scope == "global":
            query = query.where(MemoryRow.project_id.is_(None))
        if filters.category:
            query = query.where(MemoryRow.category == filters.category)
        if exclude_category is not None:
            query = query.where(MemoryRow.category != exclude_category)
        if filters.source:
            query = query.where(MemoryRow.source == filters.source)
        if filters.updatedAfter:
            query = query.where(MemoryRow.updated_at >= filters.updatedAfter.astimezone(UTC))
        if filters.updatedBefore:
            query = query.where(MemoryRow.updated_at < filters.updatedBefore.astimezone(UTC))
        if filters.query:
            terms = keywords(filters.query)
            if not terms:
                return []
            columns = (MemoryRow.normalized_text, MemoryRow.normalized_topic)
            if whole_words:
                sqlite = session.connection().connection.driver_connection
                sqlite.create_function("jarvis_memory_words", 1, word_tokens, deterministic=True)
                columns = tuple(func.jarvis_memory_words(column) for column in columns)
                terms = tuple(f" {term} " for term in terms)
            predicate, relevance = matching(columns, terms)
            query = query.where(predicate).order_by(relevance.desc())
        return session.scalars(
            query.order_by(MemoryRow.updated_at.desc(), MemoryRow.id).limit(filters.limit)
        ).all()

    def search(self, filters):
        with self.leases.session_factory() as session:
            return [record(row) for row in self._query(session, filters)]

    def recall(
        self,
        query,
        *,
        conversation_id,
        character_budget,
        exclude_category: MemoryCategory | None = None,
    ):
        """Select records within the manual recall character budget."""
        if character_budget <= 0:
            return []
        remaining = min(character_budget, 2400)

        def accept(item: MemoryRecord) -> bool:
            nonlocal remaining
            size = len(item.text)
            if size > remaining:
                return False
            remaining -= size
            return True

        return self.select_recall(
            query,
            conversation_id=conversation_id,
            accept=accept,
            exclude_category=exclude_category,
        )

    def select_recall(
        self,
        query: str,
        *,
        conversation_id: str | None,
        accept: Callable[[MemoryRecord], bool],
        exclude_category: MemoryCategory | None = None,
        semantic_endpoint: str | None = None,
        semantic_query: str | None = None,
    ) -> list[MemoryRecord]:
        """Offer eligible records in rank order and deduplicate only accepted records."""
        if not query.strip():
            return []
        with self.leases.session_factory() as session:
            if not self._workspace(session).recall_enabled:
                return []
            if conversation_id:
                self._conversation(session, conversation_id)
            controls = self._conversation_controls(session, conversation_id)
            if not controls.recallEnabled:
                return []
            filters = MemoryQuery(
                query=query[:160],
                projectId=controls.projectId,
                scope="project" if controls.projectId else "global",
                limit=12,
            )
            lexical = self._query(
                session,
                filters,
                include_global=True,
                exclude_category=exclude_category,
                whole_words=semantic_endpoint is not None,
            )
            candidates = []
            if self.embeddings and semantic_endpoint and semantic_query:
                limit = MEM0_CANDIDATE_LIMIT if self.framework else CANDIDATE_LIMIT
                recent = self._query(
                    session,
                    filters.model_copy(update={"query": None, "limit": limit}),
                    include_global=True,
                    exclude_category=exclude_category,
                )
                distinct = {}
                for row in [*lexical, *recent]:
                    key = row.project_id, row.normalized_text
                    if key not in distinct:
                        distinct[key] = row
                candidates = list(distinct.values())[:limit]

        ranked = lexical
        if candidates and self.embeddings and semantic_endpoint and semantic_query:
            inputs = [f"{row.topic}. {row.text}" if row.topic else row.text for row in candidates]
            positions = (
                self.framework.rank(semantic_endpoint, semantic_query, inputs)
                if self.framework
                else None
            )
            if positions is None:
                scores = self.embeddings.scores(
                    semantic_endpoint,
                    semantic_query,
                    inputs[:CANDIDATE_LIMIT],
                )
                positions = [
                    index
                    for index in sorted(range(len(scores)), key=lambda i: -scores[i])
                    if scores[index] >= MIN_SIMILARITY
                ]
            # Keep keyword matches first and supplement with relevant paraphrases.
            lexical_ids = {row.id for row in lexical}
            related = (candidates[index] for index in positions)
            ranked = [*lexical, *(row for row in related if row.id not in lexical_ids)]
        selected = []
        seen = set()
        for row in ranked:
            if row.normalized_text in seen:
                continue
            item = record(row)
            if accept(item):
                selected.append(item)
                seen.add(row.normalized_text)
                if len(selected) == filters.limit:
                    break
        return selected

    def search_conversations(self, filters):
        terms = keywords(filters.query)
        if not terms:
            return []
        turn = ConversationTurnRow
        scope = ConversationMemoryRow
        predicate, relevance = matching(
            (
                func.jarvis_memory_normalize(ConversationRow.title),
                func.jarvis_memory_normalize(turn.text),
                func.jarvis_memory_normalize(turn.reply),
            ),
            terms,
        )
        query = (
            select(
                turn.conversation_id,
                ConversationRow.title,
                turn.id.label("turn_id"),
                turn.text,
                turn.reply,
                turn.observed_at,
                scope.project_id,
                relevance.label("relevance"),
                func.row_number()
                .over(
                    partition_by=turn.conversation_id,
                    order_by=(relevance.desc(), turn.observed_at.desc(), turn.id),
                )
                .label("position"),
            )
            .join(ConversationRow, ConversationRow.id == turn.conversation_id)
            .outerjoin(scope, scope.conversation_id == turn.conversation_id)
            .where(turn.state == "completed", predicate)
        )
        if filters.projectId is not None:
            query = query.where(scope.project_id == filters.projectId)
        matches = query.subquery()
        with self.leases.session_factory() as session:
            # Use the same Unicode normalization as the query, including for
            # saved turns that predate personal memory.
            sqlite = session.connection().connection.driver_connection
            sqlite.create_function("jarvis_memory_normalize", 1, normalized, deterministic=True)
            rows = session.execute(
                select(matches)
                .where(matches.c.position == 1)
                .order_by(
                    matches.c.relevance.desc(), matches.c.observed_at.desc(), matches.c.turn_id
                )
                .limit(filters.limit)
            )
            return [
                ConversationMatch(
                    conversationId=row.conversation_id,
                    title=row.title,
                    turnId=row.turn_id,
                    excerpt=excerpt(row.text, row.reply, terms),
                    observedAt=utc(row.observed_at),
                    projectId=row.project_id,
                )
                for row in rows
            ]


def excerpt(text, reply, terms):
    pattern = re.compile("|".join(map(re.escape, terms)), re.IGNORECASE)
    for value in (text, reply or ""):
        # Prefer original offsets. A folded match may need to anchor to
        # the original word, for instance "strasse" within "Straße".
        match = pattern.search(value) or next(
            (
                word
                for word in re.finditer(r"\S+", value)
                if pattern.search(normalized(word.group()))
            ),
            None,
        )
        if match:
            start = max(0, match.start() - 60)
            end = start + 220
            return ("…" if start else "") + value[start:end] + ("…" if end < len(value) else "")
    return text[:220] + ("…" if len(text) > 220 else "")

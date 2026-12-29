from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import (
    JSON,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    or_,
    select,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.errors import DomainError
from app.db.base import Base
from app.db.models import SystemStateRow, TaskRow
from app.documents.formats import MEDIA_TYPES
from app.documents.parser import PARSER_SECONDS
from app.goals.repository import ConversationRow, GoalRow
from app.models.documents import Document, DocumentList, Evidence, Location
from app.repositories.process_slots import aware
from app.routine_deployment import admission_closed

PAGE_SIZE = 30
MAX_DOCUMENTS = 250
MAX_STORED_BYTES = 128 * 1024 * 1024
CLAIM_SECONDS = PARSER_SECONDS + 15


class DocumentBlobRow(Base):
    __tablename__ = "document_blobs"

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)


class DocumentRow(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("scope", "name", "digest"),
        Index("ix_documents_processing", "status", "expires_at"),
        Index("ix_documents_digest", "digest"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    digest: Mapped[str] = mapped_column(ForeignKey("document_blobs.digest"))
    scope: Mapped[str] = mapped_column(String(80))
    name: Mapped[str] = mapped_column(String(180))
    format: Mapped[str] = mapped_column(String(8))
    size: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(String(12))
    issue: Mapped[str | None] = mapped_column(Text)
    segments: Mapped[int]
    claim: Mapped[str | None] = mapped_column(String(32))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DocumentSegmentRow(Base):
    __tablename__ = "document_segments"

    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    segment: Mapped[int] = mapped_column(primary_key=True)
    location: Mapped[dict] = mapped_column(JSON)
    text: Mapped[str] = mapped_column(Text)


class ConversationDocumentRow(Base):
    __tablename__ = "conversation_documents"

    conversation_id: Mapped[str] = mapped_column(
        ForeignKey("workspace_conversations.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[str] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    __table_args__ = (Index("ix_conversation_documents_document", "document_id"),)


def snapshot(row, now):
    interrupted = row.status == "processing" and aware(row.expires_at) <= now
    return Document(
        id=row.id,
        name=row.name,
        format=row.format,
        mediaType=MEDIA_TYPES[row.format],
        size=row.size,
        projectId=row.scope or None,
        createdAt=aware(row.created_at),
        status="failed" if interrupted else row.status,
        segments=row.segments,
        issue="Processing was interrupted. Retry to continue." if interrupted else row.issue,
    )


def evidence(row, segment):
    return Evidence(
        documentId=row.id,
        fileName=row.name,
        segment=segment.segment,
        location=Location.model_validate(segment.location),
        text=segment.text,
    )


class DocumentRepository:
    def __init__(self, leases, clock=None):
        self.leases = leases
        self.clock = clock or (lambda: datetime.now(UTC))

    @contextmanager
    def _read(self):
        with self.leases.session_factory() as session:
            if session.get_bind().dialect.name == "sqlite":
                session.execute(text("BEGIN"))
            yield session

    @staticmethod
    def _get(session, identifier, project_id):
        row = session.get(DocumentRow, str(identifier))
        if row is None or row.scope != (project_id or ""):
            raise DomainError(
                "DOCUMENT_NOT_FOUND", "This document is unavailable in the selected scope.", 404
            )
        return row

    @staticmethod
    def _check_project(session, project_id):
        if (
            project_id
            and session.scalar(select(TaskRow.id).where(TaskRow.project_id == project_id).limit(1))
            is None
        ):
            raise DomainError("DOCUMENT_PROJECT_NOT_FOUND", "This project is unavailable.", 404)

    @staticmethod
    def _check_conversation(session, conversation_id, project_id, *, lock=False):
        if session.get(ConversationRow, conversation_id, with_for_update=lock) is None:
            raise DomainError(
                "DOCUMENT_CONVERSATION_NOT_FOUND", "This conversation is unavailable.", 404
            )
        goal = session.scalar(select(GoalRow).where(GoalRow.conversation_id == conversation_id))
        if goal:
            if session.get(TaskRow, goal.task_id).project_id != project_id:
                raise DomainError(
                    "DOCUMENT_CONVERSATION_SCOPE",
                    "This conversation belongs to another scope.",
                    409,
                )
        elif session.scalar(
            select(DocumentRow.id)
            .join(ConversationDocumentRow, ConversationDocumentRow.document_id == DocumentRow.id)
            .where(
                ConversationDocumentRow.conversation_id == conversation_id,
                DocumentRow.scope != (project_id or ""),
            )
            .limit(1)
        ):
            raise DomainError(
                "DOCUMENT_CONVERSATION_SCOPE", "This conversation belongs to another scope.", 409
            )

    def _event(self, session, action):
        # Generic audit/outbox events never include filenames, scope, content or document IDs.
        self.leases._add_event(
            session,
            f"documents.{action}",
            f"Local document {action}.",
            source="documents",
        )

    def upload(self, name, format, data, project_id):
        digest = sha256(data).hexdigest()
        scope = project_id or ""
        with self.leases._write() as session:
            now = self.clock()
            self._check_project(session, project_id)
            duplicate = session.scalar(
                select(DocumentRow).filter_by(scope=scope, name=name, digest=digest)
            )
            if duplicate:
                return snapshot(duplicate, now)
            count, size = session.execute(
                select(func.count(DocumentRow.id), func.sum(DocumentRow.size))
            ).one()
            if count >= MAX_DOCUMENTS or (size or 0) + len(data) > MAX_STORED_BYTES:
                raise DomainError(
                    "DOCUMENT_STORAGE_LIMIT", "Document storage is full. Remove unused files.", 409
                )
            if session.get(DocumentBlobRow, digest) is None:
                session.add(DocumentBlobRow(digest=digest, content=data))
                session.flush()
            row = DocumentRow(
                id=str(uuid4()),
                name=name,
                format=format,
                digest=digest,
                size=len(data),
                scope=scope,
                status="pending",
                segments=0,
                created_at=now,
            )
            session.add(row)
            self._event(session, "uploaded")
            return snapshot(row, now)

    def list(self, project_id, query, format, conversation_id, offset):
        with self._read() as session:
            self._check_project(session, project_id)
            statement = select(DocumentRow).where(DocumentRow.scope == (project_id or ""))
            if conversation_id:
                self._check_conversation(session, conversation_id, project_id)
                statement = statement.join(ConversationDocumentRow).where(
                    ConversationDocumentRow.conversation_id == conversation_id
                )
            if query:
                content_matches = (
                    select(DocumentSegmentRow.document_id)
                    .where(
                        DocumentSegmentRow.document_id == DocumentRow.id,
                        DocumentSegmentRow.text.icontains(query, autoescape=True),
                    )
                    .exists()
                )
                statement = statement.where(
                    or_(DocumentRow.name.icontains(query, autoescape=True), content_matches)
                )
            if format:
                statement = statement.where(DocumentRow.format == format)
            rows = session.scalars(
                statement.order_by(DocumentRow.created_at.desc(), DocumentRow.id)
                .offset(offset)
                .limit(PAGE_SIZE + 1)
            ).all()
            now = self.clock()
            return DocumentList(
                documents=[snapshot(row, now) for row in rows[:PAGE_SIZE]],
                more=len(rows) > PAGE_SIZE,
            )

    def read(self, identifier, project_id):
        with self._read() as session:
            self._check_project(session, project_id)
            return snapshot(self._get(session, identifier, project_id), self.clock())

    def original(self, identifier, project_id):
        with self._read() as session:
            self._check_project(session, project_id)
            row = self._get(session, identifier, project_id)
            return row.name, session.get(DocumentBlobRow, row.digest).content

    def segment(self, identifier, project_id, segment_index):
        with self._read() as session:
            self._check_project(session, project_id)
            row = self._get(session, identifier, project_id)
            segment = session.get(DocumentSegmentRow, (row.id, segment_index))
            if segment is None:
                raise DomainError("DOCUMENT_SEGMENT_NOT_FOUND", "This passage is unavailable.", 404)
            return evidence(row, segment)

    def claim(self, identifier, project_id):
        with self.leases._write() as session:
            self._check_project(session, project_id)
            row = self._get(session, identifier, project_id)
            now = self.clock()
            current = snapshot(row, now)
            if current.status in {"processing", "ready", "partial"}:
                return current, None
            system = session.get(SystemStateRow, 1)
            if system is None or system.emergency_stop or admission_closed(session):
                raise DomainError(
                    "DOCUMENT_PROCESSING_PAUSED", "Document processing is paused.", 409
                )
            active = session.scalar(
                select(func.count())
                .select_from(DocumentRow)
                .where(
                    DocumentRow.status == "processing",
                    DocumentRow.expires_at > now,
                )
            )
            if active >= 2:
                raise DomainError(
                    "DOCUMENT_PROCESSING_BUSY", "Document processors are busy. Retry shortly.", 409
                )
            row.status, row.issue = "processing", None
            row.claim = uuid4().hex
            row.expires_at = now + timedelta(seconds=CLAIM_SECONDS)
            blob = session.get(DocumentBlobRow, row.digest)
            return snapshot(row, now), (row.claim, blob.content)

    def finish(self, identifier, project_id, claim, segments, issue):
        with self.leases._write() as session:
            self._check_project(session, project_id)
            row = self._get(session, identifier, project_id)
            now = self.clock()
            if row.claim != claim or aware(row.expires_at) <= now:
                return snapshot(row, now)
            system = session.get(SystemStateRow, 1)
            if system is None or system.emergency_stop or admission_closed(session):
                segments, issue = (
                    [],
                    "Processing paused before extraction could be saved. Retry to continue.",
                )
            for index, segment in enumerate(segments, 1):
                session.add(
                    DocumentSegmentRow(
                        document_id=row.id,
                        segment=index,
                        text=segment.text,
                        location=segment.location.model_dump(exclude_none=True),
                    )
                )
            row.status = ("partial" if issue else "ready") if segments else "failed"
            row.issue, row.segments = issue, len(segments)
            row.claim, row.expires_at = None, None
            self._event(session, row.status)
            return snapshot(row, now)

    def passages(self, identifiers, project_id, conversation_id):
        # Use one scope-checked read transaction for every selected document.
        with self._read() as session:
            self._check_project(session, project_id)
            if conversation_id:
                self._check_conversation(session, conversation_id, project_id)
            groups = []
            for identifier in identifiers:
                row = self._get(session, identifier, project_id)
                document = snapshot(row, self.clock())
                if document.status not in {"ready", "partial"}:
                    raise DomainError(
                        "DOCUMENT_NOT_READY", f"{document.name} must finish processing first.", 409
                    )
                segments = session.scalars(
                    select(DocumentSegmentRow)
                    .filter_by(document_id=row.id)
                    .order_by(DocumentSegmentRow.segment)
                )
                groups.append((document, [evidence(row, segment) for segment in segments]))
            return groups

    def home_links(self, session, conversation_id):
        rows = session.scalars(
            select(DocumentRow)
            .join(ConversationDocumentRow)
            .where(ConversationDocumentRow.conversation_id == conversation_id)
            .order_by(DocumentRow.created_at, DocumentRow.id)
        ).all()
        if len({row.scope for row in rows}) > 1:
            return [], True
        try:
            if rows:
                self._check_project(session, rows[0].scope or None)
        except DomainError:
            return [], True
        now = self.clock()
        return [snapshot(row, now) for row in rows], False

    def validate_home_selection(self, session, selection, *, ready=False, lock=False):
        self._check_project(session, selection.projectId if selection.documentIds else None)
        for identifier in dict.fromkeys(selection.documentIds):
            if lock:
                session.get(DocumentRow, str(identifier), with_for_update=True)
            row = self._get(session, identifier, selection.projectId)
            if ready and row.status not in {"ready", "partial"}:
                raise DomainError(
                    "DOCUMENT_NOT_READY", f"{row.name} must finish processing first.", 409
                )

    def replace_home_links(self, session, conversation_id, selection):
        previous = {
            row.document_id: row
            for row in session.scalars(
                select(ConversationDocumentRow).filter_by(conversation_id=conversation_id)
            )
        }
        identifiers = {str(identifier) for identifier in selection.documentIds}
        if previous.keys() == identifiers:
            return
        for identifier in previous.keys() - identifiers:
            session.delete(previous[identifier])
        for identifier in identifiers - previous.keys():
            session.add(
                ConversationDocumentRow(conversation_id=conversation_id, document_id=identifier)
            )
        self._event(session, "associated")
        session.flush()

    def home_evidence(self, session, saved, linked):
        by_id = {document.id: document for document in linked}
        if any(
            identifier not in by_id or by_id[identifier].projectId != saved.selection.projectId
            for identifier in saved.selection.documentIds
        ):
            return None
        sources = []
        for identifier, index in saved.passages:
            if identifier not in by_id or identifier not in saved.selection.documentIds:
                return None
            segment = session.get(DocumentSegmentRow, (str(identifier), index))
            if segment is None:
                return None
            document = by_id[identifier]
            sources.append(
                Evidence(
                    documentId=document.id,
                    fileName=document.name,
                    segment=index,
                    location=Location.model_validate(segment.location),
                    text=segment.text,
                )
            )
        return sources

    def associate(self, identifiers, project_id, conversation_id):
        with self.leases._write() as session:
            self._check_project(session, project_id)
            self._check_conversation(session, conversation_id, project_id, lock=True)
            changed = False
            for identifier in dict.fromkeys(identifiers):
                row = self._get(session, identifier, project_id)
                if session.get(ConversationDocumentRow, (conversation_id, row.id)) is None:
                    session.add(
                        ConversationDocumentRow(conversation_id=conversation_id, document_id=row.id)
                    )
                    changed = True
            if changed:
                self._event(session, "associated")

    def delete(self, identifier, project_id):
        with self.leases._write() as session:
            row = self._get(session, identifier, project_id)
            digest = row.digest
            session.delete(row)
            session.flush()
            if session.scalar(select(DocumentRow.id).filter_by(digest=digest).limit(1)) is None:
                session.delete(session.get(DocumentBlobRow, digest))
            self._event(session, "deleted")

"""Persist private document originals, excerpts and scoped associations."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_document_library"
down_revision = "20261224_home_provider_join"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "document_blobs",
        sa.Column("digest", sa.String(64), primary_key=True),
        sa.Column("content", sa.LargeBinary(), nullable=False),
    )
    op.create_table(
        "documents",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("digest", sa.String(64), sa.ForeignKey("document_blobs.digest"), nullable=False),
        sa.Column("scope", sa.String(80), nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("format", sa.String(8), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("issue", sa.Text()),
        sa.Column("segments", sa.Integer(), nullable=False),
        sa.Column("claim", sa.String(32)),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("scope", "name", "digest"),
    )
    op.create_index("ix_documents_processing", "documents", ["status", "expires_at"])
    op.create_index("ix_documents_digest", "documents", ["digest"])
    op.create_table(
        "document_segments",
        sa.Column(
            "document_id",
            sa.String(36),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("segment", sa.Integer(), primary_key=True),
        sa.Column("location", sa.JSON(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
    )
    op.create_table(
        "conversation_documents",
        sa.Column(
            "conversation_id",
            sa.String(80),
            sa.ForeignKey("workspace_conversations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "document_id",
            sa.String(36),
            sa.ForeignKey("documents.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index("ix_conversation_documents_document", "conversation_documents", ["document_id"])


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM documents LIMIT 1")).first():
        raise RuntimeError(
            "Download and remove Library documents before downgrading document storage."
        )
    op.drop_table("conversation_documents")
    op.drop_table("document_segments")
    op.drop_table("documents")
    op.drop_table("document_blobs")

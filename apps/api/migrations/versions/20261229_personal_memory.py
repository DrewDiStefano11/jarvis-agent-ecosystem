"""Add personal memory and local conversation scope controls."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_personal_memory"
down_revision = "20261224_home_provider_join"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "personal_memories",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("normalized_text", sa.Text(), nullable=False),
        sa.Column("topic", sa.String(100)),
        sa.Column("normalized_topic", sa.String(200)),
        sa.Column("project_id", sa.String(80)),
        sa.Column("category", sa.String(20), nullable=False),
        sa.Column("source", sa.String(20), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("active_key", sa.String(64), unique=True),
        sa.Column("conversation_id", sa.String(80), sa.ForeignKey("workspace_conversations.id")),
        sa.Column("turn_id", sa.String(36), sa.ForeignKey("home_conversation_turns.id")),
        sa.Column("supersedes_id", sa.String(36), sa.ForeignKey("personal_memories.id")),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_personal_memory_scope",
        "personal_memories",
        ["status", "project_id", "category", "updated_at"],
    )
    controls = op.create_table(
        "workspace_memory_controls",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("recall_enabled", sa.Boolean(), nullable=False),
    )
    op.bulk_insert(controls, [{"id": 1, "recall_enabled": False}])
    op.create_table(
        "conversation_memory_controls",
        sa.Column(
            "conversation_id",
            sa.String(80),
            sa.ForeignKey("workspace_conversations.id"),
            primary_key=True,
        ),
        sa.Column("project_id", sa.String(80)),
        sa.Column("recall_enabled", sa.Boolean(), nullable=False),
    )
    op.create_index(
        "ix_conversation_memory_controls_project_id", "conversation_memory_controls", ["project_id"]
    )

    op.create_table(
        "personal_conversation_summaries",
        sa.Column(
            "conversation_id",
            sa.String(80),
            sa.ForeignKey("workspace_conversations.id"),
            primary_key=True,
        ),
        sa.Column("completed_turns", sa.Integer(), nullable=False),
        sa.Column("excerpts", sa.JSON(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade():
    for table in (
        "personal_memories",
        "conversation_memory_controls",
        "personal_conversation_summaries",
    ):
        if op.get_bind().execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Personal memory downgrade would discard workspace records.")
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM workspace_memory_controls WHERE recall_enabled"))
        .first()
    ):
        raise RuntimeError("Personal memory downgrade would discard the workspace recall setting.")
    op.drop_table("personal_conversation_summaries")
    op.drop_table("conversation_memory_controls")
    op.drop_table("workspace_memory_controls")
    op.drop_table("personal_memories")

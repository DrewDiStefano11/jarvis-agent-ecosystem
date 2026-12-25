"""Persist bounded local Home conversation turns without creating tasks."""

import sqlalchemy as sa
from alembic import op

revision = "20261224_home_conversations"
down_revision = "20261218_manual_test_history"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "home_conversation_turns",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "conversation_id",
            sa.String(80),
            sa.ForeignKey("workspace_conversations.id"),
            nullable=False,
        ),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("reply", sa.Text()),
        sa.Column("model", sa.String(200)),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True)),
        sa.Column("state", sa.String(12), nullable=False),
    )
    op.create_index(
        "ix_home_turn_conversation",
        "home_conversation_turns",
        ["conversation_id", "state", "started_at", "id"],
    )


def downgrade():
    op.drop_table("home_conversation_turns")

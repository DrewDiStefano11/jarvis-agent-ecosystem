"""Persist private Home accepted-work selections without result bodies."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_home_accepted_work"
down_revision = "20261229_document_library"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "home_accepted_work_selections",
        sa.Column(
            "conversation_id",
            sa.String(80),
            sa.ForeignKey("workspace_conversations.id"),
            primary_key=True,
        ),
        sa.Column("actor_id", sa.String(80), primary_key=True),
        sa.Column("project_id", sa.String(80)),
        sa.Column("references", sa.JSON(), nullable=False),
    )


def downgrade():
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM home_accepted_work_selections LIMIT 1"))
        .scalar()
    ):
        raise RuntimeError("Clear saved accepted-work selections before downgrade.")
    op.drop_table("home_accepted_work_selections")

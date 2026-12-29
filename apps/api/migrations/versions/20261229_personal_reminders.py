"""Add durable local operator reminders."""

import sqlalchemy as sa
from alembic import op

revision = "20261229_personal_reminders"
down_revision = "20261229_home_accepted_work"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "personal_reminders",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("state", sa.String(12), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("snoozed_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("details", sa.JSON(), nullable=False),
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM personal_reminders LIMIT 1")).scalar():
        raise RuntimeError("Clear saved reminders before downgrade.")
    op.drop_table("personal_reminders")

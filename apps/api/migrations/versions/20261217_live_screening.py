"""Record authorized live screening runs and terminal reports."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_live_screening"
down_revision = "20261217_screening_history"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "screening_live_runs",
        sa.Column("actor_id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("plan", sa.JSON(), nullable=False),
        sa.Column("plan_hash", sa.String(64), nullable=False),
        sa.Column("report", sa.JSON(none_as_null=True)),
    )
    op.create_index(
        "ix_screening_live_runs_recent",
        "screening_live_runs",
        ["actor_id", "started_at", "run_id"],
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM screening_live_runs LIMIT 1")).first():
        raise RuntimeError("Export and preserve live benchmark history before removing its schema.")
    op.drop_index("ix_screening_live_runs_recent", table_name="screening_live_runs")
    op.drop_table("screening_live_runs")

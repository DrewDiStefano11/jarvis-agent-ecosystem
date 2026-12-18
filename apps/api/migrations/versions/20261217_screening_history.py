"""Store completed fixture comparisons by operator."""

import sqlalchemy as sa
from alembic import op

revision = "20261217_screening_history"
down_revision = "20261202_followups"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "screening_fixture_runs",
        sa.Column("actor_id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("comparison", sa.JSON(), nullable=False),
    )
    op.create_index(
        "ix_screening_fixture_runs_recent",
        "screening_fixture_runs",
        ["actor_id", "created_at", "run_id"],
    )


def downgrade():
    op.drop_index("ix_screening_fixture_runs_recent", table_name="screening_fixture_runs")
    op.drop_table("screening_fixture_runs")

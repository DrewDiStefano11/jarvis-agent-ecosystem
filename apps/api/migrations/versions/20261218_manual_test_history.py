"""Record safe metrics for individually approved model tests."""

import sqlalchemy as sa
from alembic import op

revision = "20261218_manual_test_history"
down_revision = "20261217_live_screening"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "manual_model_test_runs",
        sa.Column("actor_id", sa.String(80), primary_key=True),
        sa.Column("run_id", sa.String(36), primary_key=True),
        sa.Column("provider_name", sa.String(200), nullable=False),
        sa.Column("integration", sa.String(40), nullable=False),
        sa.Column("model", sa.String(200), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("measurement", sa.JSON(none_as_null=True)),
    )
    op.create_index(
        "ix_manual_model_test_runs_recent",
        "manual_model_test_runs",
        ["actor_id", "started_at", "run_id"],
    )


def downgrade():
    if op.get_bind().execute(sa.text("SELECT 1 FROM manual_model_test_runs LIMIT 1")).first():
        raise RuntimeError(
            "Export and preserve manual model test history before removing its schema."
        )
    op.drop_index("ix_manual_model_test_runs_recent", table_name="manual_model_test_runs")
    op.drop_table("manual_model_test_runs")

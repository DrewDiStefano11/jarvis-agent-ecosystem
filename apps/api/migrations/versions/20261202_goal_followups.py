"""Preserve immutable native goal follow-up links without rewriting task history."""

import sqlalchemy as sa
from alembic import op

revision = "20261202_followups"
down_revision = "20261106_goal_plans"
branch_labels = None
depends_on = None


def upgrade():
    # SQLite supports nullable REFERENCES columns without rebuilding the parent
    # table, which already has durable planning admission foreign keys.
    if op.get_bind().dialect.name == "sqlite":
        op.execute(
            "ALTER TABLE workspace_goals ADD COLUMN continued_from_goal_id VARCHAR(80) REFERENCES workspace_goals(id)"
        )
    else:
        op.add_column(
            "workspace_goals",
            sa.Column(
                "continued_from_goal_id",
                sa.String(80),
                sa.ForeignKey("workspace_goals.id"),
                nullable=True,
            ),
        )
    op.create_index(
        "ix_workspace_goals_continued_from_goal_id", "workspace_goals", ["continued_from_goal_id"]
    )


def downgrade():
    if (
        op.get_bind()
        .execute(
            sa.text("SELECT COUNT(*) FROM workspace_goals WHERE continued_from_goal_id IS NOT NULL")
        )
        .scalar()
    ):
        raise RuntimeError("Preserve saved follow-up history before downgrade")
    op.drop_index("ix_workspace_goals_continued_from_goal_id", table_name="workspace_goals")
    op.drop_column("workspace_goals", "continued_from_goal_id")

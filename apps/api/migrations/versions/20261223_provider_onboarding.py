"""Persist bounded provider catalog work across process restarts."""

import sqlalchemy as sa
from alembic import op

revision = "20261223_provider_onboarding"
down_revision = "20261218_manual_test_history"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "model_provider_onboarding",
        sa.Column(
            "provider_name",
            sa.String(120),
            sa.ForeignKey("model_provider_profiles.provider_name"),
            primary_key=True,
        ),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("actor_id", sa.String(80), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("claim_token", sa.String(32)),
        sa.Column("next_check_at", sa.DateTime(timezone=True)),
        sa.Column("last_checked_at", sa.DateTime(timezone=True)),
        sa.Column("catalog", sa.JSON()),
        sa.Column("blocker", sa.String(40)),
    )


def downgrade():
    op.drop_table("model_provider_onboarding")

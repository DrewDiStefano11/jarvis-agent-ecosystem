"""Persist the last scoped live provider test and its dispatch state."""

import sqlalchemy as sa
from alembic import op

revision = "20261223_provider_live_test"
down_revision = "20261223_provider_onboarding"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("model_provider_onboarding", sa.Column("live_test", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("model_provider_onboarding", "live_test")

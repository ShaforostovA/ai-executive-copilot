"""Keep owner choices separate from replaceable AI results."""

import sqlalchemy as sa

from alembic import op

revision = "v1_20261217_0001"
down_revision = "v1_20261216_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("source_messages", sa.Column("manual_score", sa.Integer()))
    op.add_column(
        "source_messages",
        sa.Column("hidden", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "minutes_items",
        sa.Column("completed", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("minutes_items", "completed")
    op.drop_column("source_messages", "hidden")
    op.drop_column("source_messages", "manual_score")

"""Independent cursors and initial scope for permitted IMAP folders."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "v1_20261217_0003"
down_revision = "v1_20261217_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "connections", sa.Column("mail_options", JSONB(), nullable=False, server_default="{}")
    )


def downgrade() -> None:
    op.drop_column("connections", "mail_options")

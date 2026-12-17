"""Bind chat consent to one explicitly confirmed link."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "v1_20261217_0002"
down_revision = "v1_20261217_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "telegram_links", sa.Column("import_chats", JSONB(), nullable=False, server_default="[]")
    )


def downgrade() -> None:
    op.drop_column("telegram_links", "import_chats")

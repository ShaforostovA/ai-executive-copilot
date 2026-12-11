"""RC5 calendar notifications: meeting reminder lead time.

Follows rc5_20261210_0001. RC4 `20261210_0003` is a sibling branch from 20261126_0002; after
both are merged into main a single empty merge revision joins the heads (docs/RC5_HANDOFF.md).
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "rc5_20261210_0002"
down_revision: str | None = "rc5_20261210_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "notification_settings",
        sa.Column("meeting_lead_minutes", sa.SmallInteger(), nullable=False, server_default="15"),
    )
    op.create_check_constraint(
        "ck_notification_settings_meeting_lead",
        "notification_settings",
        "meeting_lead_minutes BETWEEN 5 AND 240",
    )


def downgrade() -> None:
    op.drop_constraint(
        "ck_notification_settings_meeting_lead", "notification_settings", type_="check"
    )
    op.drop_column("notification_settings", "meeting_lead_minutes")

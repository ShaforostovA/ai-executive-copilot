"""Managed access and policy. Existing users keep ordinary privileges."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "lite_20261223_01"
down_revision = "v1_20261217_0003"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "users", sa.Column("access_role", sa.String(16), nullable=False, server_default="user")
    )
    op.add_column("users", sa.Column("preferences", JSONB, nullable=False, server_default="{}"))
    op.create_table(
        "system_policy",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=False),
        sa.Column("config", JSONB, nullable=False),
    )
    op.execute("INSERT INTO system_policy(id,config) VALUES (1,'{}')")
    op.create_table(
        "control_events",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("actor", sa.Uuid),
        sa.Column("organization_id", sa.Uuid),
        sa.Column("action", sa.String(128), nullable=False),
    )


def downgrade():
    op.drop_table("control_events")
    op.drop_table("system_policy")
    op.drop_column("users", "preferences")
    op.drop_column("users", "access_role")

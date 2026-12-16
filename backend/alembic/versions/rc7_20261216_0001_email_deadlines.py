"""Explicit email deadlines extracted by the structured AI analysis.

Parent: `rc6_20261214_0001`. All columns are nullable and backward compatible.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "rc7_20261216_0001"
down_revision: str | None = "rc6_20261214_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "analysis_results",
        sa.Column("deadline_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "analysis_results",
        sa.Column("deadline_text", sa.String(500), nullable=True),
    )
    op.add_column(
        "analysis_results",
        sa.Column("deadline_timezone", sa.String(100), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("analysis_results", "deadline_timezone")
    op.drop_column("analysis_results", "deadline_text")
    op.drop_column("analysis_results", "deadline_at")

"""Per-claim fencing tokens for semantic indexing jobs.

Parent: `rc7_20261216_0001`. Existing leased jobs are safely requeued once.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "v1_20261216_0001"
down_revision: str | None = "rc7_20261216_0001"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("semantic_index_jobs", sa.Column("lease_token", sa.Uuid(), nullable=True))
    op.execute(
        "UPDATE semantic_index_jobs SET status = 'QUEUED', lease_owner = NULL, "
        "lease_until = NULL, next_attempt_at = now(), updated_at = now() "
        "WHERE status = 'LEASED'"
    )
    op.create_check_constraint(
        "semantic_lease_complete",
        "semantic_index_jobs",
        "status <> 'LEASED' OR (lease_owner IS NOT NULL AND lease_until IS NOT NULL "
        "AND lease_token IS NOT NULL)",
    )


def downgrade() -> None:
    op.drop_constraint("semantic_lease_complete", "semantic_index_jobs", type_="check")
    op.execute(
        "UPDATE semantic_index_jobs SET status = 'QUEUED', lease_owner = NULL, "
        "lease_until = NULL, next_attempt_at = now(), updated_at = now() "
        "WHERE status = 'LEASED'"
    )
    op.drop_column("semantic_index_jobs", "lease_token")

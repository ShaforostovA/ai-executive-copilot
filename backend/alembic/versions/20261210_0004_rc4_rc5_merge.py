"""Merge RC4 calendar and RC5 Telegram migration branches."""

from collections.abc import Sequence

revision: str = "20261210_0004"
down_revision: tuple[str, str] = ("20261210_0003", "rc5_20261210_0001")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass

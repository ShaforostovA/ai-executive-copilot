from pathlib import Path

from alembic.script import ScriptDirectory

_BACKEND = Path(__file__).parents[1]


def test_alembic_has_single_merged_rc4_rc5_head() -> None:
    scripts = ScriptDirectory(str(_BACKEND / "alembic"))

    assert scripts.get_heads() == ["20261210_0004"]


def test_rc4_rc5_merge_has_both_parents() -> None:
    scripts = ScriptDirectory(str(_BACKEND / "alembic"))
    merge = scripts.get_revision("20261210_0004")

    assert merge is not None
    assert merge.down_revision == ("20261210_0003", "rc5_20261210_0002")

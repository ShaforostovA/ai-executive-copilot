from pathlib import Path

from alembic.script import ScriptDirectory

_BACKEND = Path(__file__).parents[1]


def test_alembic_has_single_v1_head_on_top_of_rc6_rc8_persistence() -> None:
    scripts = ScriptDirectory(str(_BACKEND / "alembic"))

    assert scripts.get_heads() == ["lite_20261223_01"]
    assert scripts.get_revision("lite_20261223_01").down_revision == "v1_20261217_0003"
    assert scripts.get_revision("v1_20261217_0003").down_revision == "v1_20261217_0002"
    assert scripts.get_revision("v1_20261217_0002").down_revision == "v1_20261217_0001"
    assert scripts.get_revision("v1_20261217_0001").down_revision == "v1_20261216_0001"
    v1 = scripts.get_revision("v1_20261216_0001")
    assert v1 is not None and v1.down_revision == "rc7_20261216_0001"
    rc7 = scripts.get_revision("rc7_20261216_0001")
    assert rc7 is not None and rc7.down_revision == "rc6_20261214_0001"
    rc6 = scripts.get_revision("rc6_20261214_0001")
    assert rc6 is not None and rc6.down_revision == "rc8_20261214_0001"
    rc8 = scripts.get_revision("rc8_20261214_0001")
    assert rc8 is not None and rc8.down_revision == "20261210_0004"


def test_rc4_rc5_merge_has_both_parents() -> None:
    scripts = ScriptDirectory(str(_BACKEND / "alembic"))
    merge = scripts.get_revision("20261210_0004")

    assert merge is not None
    assert merge.down_revision == ("20261210_0003", "rc5_20261210_0002")

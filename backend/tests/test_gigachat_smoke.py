import importlib.util
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from copilot_api.core.config import Settings
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import AttentionItem

_SCRIPT_PATH = Path(__file__).parents[1] / "scripts" / "gigachat_smoke.py"
_SCRIPT_SPEC = importlib.util.spec_from_file_location("gigachat_smoke", _SCRIPT_PATH)
assert _SCRIPT_SPEC is not None and _SCRIPT_SPEC.loader is not None
gigachat_smoke = importlib.util.module_from_spec(_SCRIPT_SPEC)
_SCRIPT_SPEC.loader.exec_module(gigachat_smoke)


class UnicodeProvider:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        return None

    async def analyze(self, source) -> AttentionItem:
        return AttentionItem(
            item_id=uuid4(),
            tenant_id=source.tenant_id,
            owner_id=source.owner_id,
            source_id=source.source_id,
            score=88,
            summary="Срочно утвердить бюджет",
            importance_reason="Дедлайн сегодня",
            next_step="Утвердить документ до 18:00",
            source_timestamp=datetime.now(UTC),
            data_origin=DataOrigin.LIVE,
        )


@pytest.mark.asyncio
async def test_smoke_prints_unicode_result(monkeypatch: pytest.MonkeyPatch, capsys) -> None:
    monkeypatch.setattr(
        gigachat_smoke,
        "GigaChatProvider",
        lambda settings: UnicodeProvider(),
    )
    monkeypatch.setattr(
        gigachat_smoke,
        "Settings",
        lambda: Settings(gigachat_enabled=True, live_acceptance_completion_limit=1),
    )

    await gigachat_smoke.run_smoke(confirm_live=True)

    output = capsys.readouterr().out
    assert "Срочно утвердить бюджет" in output
    assert "Дедлайн сегодня" in output
    assert "Утвердить документ до 18:00" in output


@pytest.mark.asyncio
async def test_smoke_requires_persistent_live_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        gigachat_smoke,
        "Settings",
        lambda: Settings(gigachat_enabled=True),
    )
    monkeypatch.setattr(
        gigachat_smoke,
        "GigaChatProvider",
        lambda settings: pytest.fail("Provider must not start without a live limit"),
    )

    with pytest.raises(SystemExit, match="COPILOT_LIVE_ACCEPTANCE_COMPLETION_LIMIT"):
        await gigachat_smoke.run_smoke(confirm_live=True)

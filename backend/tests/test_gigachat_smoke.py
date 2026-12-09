from datetime import UTC, datetime
from uuid import uuid4

import pytest
from backend.scripts.gigachat_smoke import run_smoke

from copilot_api.core.config import Settings
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import AttentionItem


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
        "backend.scripts.gigachat_smoke.GigaChatProvider",
        lambda settings: UnicodeProvider(),
    )
    monkeypatch.setattr(
        "backend.scripts.gigachat_smoke.Settings",
        lambda: Settings(gigachat_enabled=True),
    )

    await run_smoke(confirm_live=True)

    output = capsys.readouterr().out
    assert "Срочно утвердить бюджет" in output
    assert "Дедлайн сегодня" in output
    assert "Утвердить документ до 18:00" in output

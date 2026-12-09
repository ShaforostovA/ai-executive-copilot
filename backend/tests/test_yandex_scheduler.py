import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker

from copilot_api.core.config import Settings
from copilot_api.services.yandex_scheduler import YandexSyncScheduler


@pytest.mark.asyncio
async def test_yandex_auto_sync_is_disabled_by_default() -> None:
    settings = Settings(_env_file=None)
    scheduler = YandexSyncScheduler(async_sessionmaker(), settings)

    assert settings.yandex_auto_sync_enabled is False
    assert scheduler.active is False
    assert await scheduler.run() is None


def test_yandex_auto_sync_retry_bounds_are_validated() -> None:
    with pytest.raises(ValueError, match="retry max"):
        Settings(
            _env_file=None,
            yandex_auto_sync_retry_base_seconds=10,
            yandex_auto_sync_retry_max_seconds=5,
        )

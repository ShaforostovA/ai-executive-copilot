# ruff: noqa: F811  (pytest fixtures imported from rc5_support)
"""RC5 Telegram bot commands, callbacks and polling on PostgreSQL with the mock transport."""

from datetime import UTC, datetime, timedelta

import pytest
from rc5_support import (  # noqa: F401
    add_analysis,
    add_connection,
    calendar_unavailable,
    create_owner,
    database_url,
    rc5_migrated,
    session_factory,
)
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import create_async_engine

from copilot_api.infrastructure.database.models import AIRequest
from copilot_api.notifications.settings_service import NotificationSettingsService
from copilot_api.telegram.bot import BotService, TelegramPoller
from copilot_api.telegram.linking import TelegramLinkService
from copilot_api.telegram.models import TelegramLink
from copilot_api.telegram.settings import TelegramSettings
from copilot_api.telegram.transport import MockTelegramTransport

pytestmark = pytest.mark.asyncio
USER = 900000001
SETTINGS = TelegramSettings(
    _env_file=None,
    transport="mock",
    web_app_url="https://copilot.example.test",
    start_attempts_per_window=5,
)


def message(
    text: str,
    user: int = USER,
    chat: int | None = None,
    chat_type: str = "private",
    update_id: int = 1,
) -> dict:
    return {
        "update_id": update_id,
        "message": {
            "message_id": update_id,
            "from": {"id": user, "is_bot": False, "username": "synthetic"},
            "chat": {"id": chat if chat is not None else user, "type": chat_type},
            "text": text,
        },
    }


def callback(data: str, user: int = USER, update_id: int = 100) -> dict:
    return {
        "update_id": update_id,
        "callback_query": {
            "id": f"cb-{update_id}",
            "from": {"id": user},
            "message": {"message_id": 55, "chat": {"id": user, "type": "private"}},
            "data": data,
        },
    }


async def linked_bot(factory, owner, user: int = USER):
    transport = MockTelegramTransport()
    bot = BotService(factory, transport, SETTINGS)
    async with factory() as session:
        token = (
            await TelegramLinkService(session).issue_token(owner.organization_id, owner.user_id)
        ).token
    await bot.handle_update(message(f"/start {token}", user))
    async with factory() as session:
        await TelegramLinkService(session).confirm(owner.organization_id, owner.user_id)
    transport.sent.clear()
    return bot, transport


async def last_text(bot: BotService, transport: MockTelegramTransport, text: str, **kwargs) -> str:
    await bot.handle_update(message(text, **kwargs))
    return transport.sent[-1].text


async def test_start_links_only_after_confirmation_and_limits_bruteforce(session_factory) -> None:
    owner = await create_owner(session_factory)
    transport = MockTelegramTransport()
    bot = BotService(session_factory, transport, SETTINGS)
    assert "не подключен" in await last_text(bot, transport, "/important")
    async with session_factory() as session:
        token = (
            await TelegramLinkService(session).issue_token(owner.organization_id, owner.user_id)
        ).token
    assert "только в личном чате" in await last_text(
        bot, transport, f"/start {token}", chat=-1001, chat_type="group"
    )
    assert "подтвердите" in await last_text(bot, transport, f"/start {token}")
    assert "не подключен" in await last_text(bot, transport, "/status")  # still pending
    for _ in range(4):
        assert "недействителен" in await last_text(bot, transport, "/start " + "x" * 43)
    assert "Слишком много попыток" in await last_text(bot, transport, "/start " + "y" * 43)


async def test_commands_use_saved_data_with_owner_isolation(session_factory) -> None:
    owner = await create_owner(session_factory)
    stranger = await create_owner(session_factory, email="stranger@example.test")
    await add_analysis(session_factory, owner, score=93)
    await add_analysis(session_factory, owner, score=71)
    await add_analysis(session_factory, owner, score=20)
    await add_analysis(session_factory, stranger, score=99)
    await add_connection(session_factory, owner, status="ERROR")
    bot, transport = await linked_bot(session_factory, owner)

    important = await last_text(bot, transport, "/important")
    assert important.index("93/100") < important.index("71/100")
    assert "99/100" not in important and "20/100" not in important
    assert "Synthetic summary" not in important  # MINIMAL by default

    status = await last_text(bot, transport, "/status")
    assert "Яндекс Почта: ошибка" in status and calendar_unavailable(status)

    summary = await last_text(bot, transport, "/summary")
    assert "Сводка" in summary and "Новых событий: 3" in summary
    assert "Требуют внимания интеграции: Яндекс Почта" in summary

    today = await last_text(bot, transport, "/today")
    assert "Писем с анализом: 3" in today and calendar_unavailable(today)
    assert "Дедлайны" in today

    assert "Неизвестная команда" in await last_text(bot, transport, "/foo")
    assert "/status" in await last_text(bot, transport, "/help")
    async with session_factory() as session:
        assert (
            await session.execute(select(func.count()).select_from(AIRequest))
        ).scalar_one() == 0


async def test_commands_reject_foreign_chat(session_factory) -> None:
    owner = await create_owner(session_factory)
    await add_analysis(session_factory, owner, score=93)
    bot, transport = await linked_bot(session_factory, owner)
    # Same Telegram user id, but a different private chat id is not the linked chat.
    assert "не подключен" in await last_text(bot, transport, "/important", chat=USER + 7)
    assert "не подключен" in await last_text(bot, transport, "/important", user=USER + 1)


async def test_settings_mute_and_unlink_callbacks(session_factory) -> None:
    owner = await create_owner(session_factory)
    await add_analysis(session_factory, owner, score=93)
    bot, transport = await linked_bot(session_factory, owner)
    await bot.handle_update(message("/settings"))
    keyboard = transport.sent[-1].keyboard["inline_keyboard"]
    assert keyboard[0][0]["callback_data"] == "mode:MINIMAL"
    assert keyboard[-1][0]["url"] == "https://copilot.example.test/notifications"

    await bot.handle_update(callback("mode:STANDARD"))
    assert transport.callback_answers[-1] == ("cb-100", "Сохранено")
    assert "стандартный" in transport.edited[-1].text
    assert "Synthetic summary 93" in await last_text(bot, transport, "/important")

    await bot.handle_update(callback("toggle:morning", update_id=101))
    async with session_factory() as session:
        stored = await NotificationSettingsService(session).get(
            owner.organization_id, owner.user_id
        )
    assert stored.morning_digest_enabled is True and stored.content_mode == "STANDARD"

    await bot.handle_update(callback("mute:60", update_id=102))
    async with session_factory() as session:
        muted = await NotificationSettingsService(session).get(owner.organization_id, owner.user_id)
    assert muted.muted_until is not None
    assert timedelta(minutes=59) < muted.muted_until - datetime.now(UTC) <= timedelta(minutes=60)
    await bot.handle_update(callback("mute:off", update_id=103))

    await bot.handle_update(callback("unlink:yes", user=USER + 5, update_id=104))
    assert transport.callback_answers[-1][1] == "Telegram не подключен."
    await bot.handle_update(callback("unlink:no", update_id=105))
    assert "отменено" in transport.edited[-1].text
    await bot.handle_update(callback("unlink:yes", update_id=106))
    async with session_factory() as session:
        link = (
            await session.execute(select(TelegramLink).where(TelegramLink.status != "EXPIRED"))
        ).scalar_one()
    assert (link.status, link.close_reason) == ("REVOKED", "telegram_unlink")
    assert "не подключен" in await last_text(bot, transport, "/important")


async def test_poller_persists_offset_and_survives_bad_updates(
    session_factory, rc5_migrated
) -> None:
    owner = await create_owner(session_factory)
    bot, transport = await linked_bot(session_factory, owner)
    transport.updates = [
        message("/help", update_id=10),
        {"update_id": 11, "message": {"chat": {"id": 1, "type": "private"}, "text": "/status"}},
        message("/status", update_id=12),
    ]
    engine = create_async_engine(rc5_migrated)
    poller = TelegramPoller(engine, session_factory, transport, bot, SETTINGS)
    assert await poller.load_offset() is None
    offset = await poller.poll_once(None)
    assert offset == 13 and await poller.load_offset() == 13
    assert len(transport.sent) == 2  # update 11 is malformed and skipped without stopping
    # Restart: a new poller resumes after the last confirmed update.
    restarted = TelegramPoller(engine, session_factory, transport, bot, SETTINGS)
    assert await restarted.poll_once(await restarted.load_offset()) == 13
    assert len(transport.sent) == 2
    await poller.save_offset(5)  # offsets never move backwards
    assert await poller.load_offset() == 13
    await engine.dispose()


async def test_opt_in_import_is_owner_scoped_and_idempotent(session_factory):
    from uuid import uuid4

    from copilot_api.core.config import Settings
    from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
    from copilot_api.schemas.common import DataOrigin
    from copilot_api.schemas.dashboard import AttentionItem
    from copilot_api.telegram.intake import MessageIntake

    class Provider:
        synthetic_only = True

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        async def analyze(self, source):
            return AttentionItem(
                item_id=uuid4(),
                tenant_id=source.tenant_id,
                owner_id=source.owner_id,
                source_id=source.source_id,
                score=90,
                summary="marker",
                importance_reason="test",
                next_step="review",
                source_timestamp=source.source_timestamp,
                data_origin=DataOrigin.DEMO,
            )

    owner = await create_owner(session_factory)
    bot, transport = await linked_bot(session_factory, owner)
    bot.intake = MessageIntake(
        Settings(_env_file=None, gigachat_enabled=True),
        transport,
        "mock",
        provider_factory=lambda _: Provider(),
    )

    async def send(value, index, group=False):
        update = message(
            value,
            chat=-20 if group else USER,
            chat_type="group" if group else "private",
            update_id=index,
        )
        update["message"]["date"] = 1800000000
        await bot.handle_update(update)

    await send("ignored", 1)
    await send("/import_on", 2)
    await send("marker", 3)
    await send("marker", 3)
    await send("/import_off", 4)
    await send("ignored", 5)
    await send("/import_on", 6, True)
    await send("ignored", 7, True)

    async def admin(chat, user):
        return chat == -20 and user == USER

    transport.is_chat_admin = admin
    await send("/import_on", 8, True)
    await send("group marker", 9, True)
    await send("/import_off", 10, True)
    await send("ignored", 11, True)
    async with session_factory() as session:
        repo = PostgresDashboardRepository(session)
        digest = await repo.get_current_digest(owner.organization_id, owner.user_id)
        assert len(digest.attention_items) == 2
        assert all(
            i.source_type == "telegram" and i.data_origin == DataOrigin.DEMO
            for i in digest.attention_items
        )
        assert not (await repo.get_current_digest(owner.organization_id, uuid4())).attention_items

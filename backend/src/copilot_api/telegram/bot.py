"""Telegram bot commands and long-polling runner with opt-in text imports.

Every command re-resolves the ACTIVE link by Telegram user id and checks that the chat is the
linked private chat; data is always read with the linked organization/owner filters.
Commands use saved analyses only and never call GigaChat.
"""

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from copilot_api.core.request_guards import SlidingWindowRateLimiter
from copilot_api.notifications.calendar_feed import CalendarFeed, default_calendar_feed
from copilot_api.notifications.categories import ContentMode, local_now
from copilot_api.notifications.digest import DigestService, local_day_bounds
from copilot_api.notifications.rendering import (
    RenderContext,
    content_mode_label,
    event_block,
    h,
    link,
    provider_label,
    render_agenda,
    render_digest,
)
from copilot_api.notifications.settings_service import (
    NotificationSettings,
    NotificationSettingsService,
    NotificationSettingsUpdate,
)
from copilot_api.notifications.sources import EventReader
from copilot_api.telegram.intake import MessageIntake
from copilot_api.telegram.linking import TelegramLinkService
from copilot_api.telegram.messages import (
    HELP_TEXT,
    NOT_LINKED_TEXT,
    PRIVATE_ONLY_TEXT,
    start_reply,
)
from copilot_api.telegram.models import TelegramBotState, TelegramLink
from copilot_api.telegram.settings import TelegramSettings
from copilot_api.telegram.transport import (
    InlineButton,
    InlineKeyboard,
    TelegramConflict,
    TelegramError,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramTransport,
)

logger = logging.getLogger(__name__)

BOT_COMMANDS: list[tuple[str, str]] = [
    ("start", "Подключение аккаунта"),
    ("help", "Справка"),
    ("status", "Состояние подключения и интеграций"),
    ("important", "Самые важные события"),
    ("summary", "Краткая сводка"),
    ("today", "Что пришло сегодня"),
    ("settings", "Настройки уведомлений"),
    ("mute", "Временно отключить уведомления"),
    ("unlink", "Отключить Telegram"),
]
STATUS_LABELS = {
    "CONNECTED": "подключено",
    "NOT_CONFIGURED": "не подтверждено",
    "DEGRADED": "есть задержки",
    "ERROR": "ошибка",
}
TOGGLES = {
    "urgent": ("urgent_enabled", "Срочные"),
    "email": ("email_enabled", "Письма"),
    "morning": ("morning_digest_enabled", "Утренний дайджест"),
    "evening": ("evening_summary_enabled", "Вечерняя сводка"),
}
IMPORTANT_LIMIT = 5


@dataclass(frozen=True)
class Reply:
    text: str
    keyboard: InlineKeyboard | None = None


class BotService:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        transport: TelegramTransport,
        settings: TelegramSettings,
        *,
        intake: MessageIntake | None = None,
        calendar: CalendarFeed | None = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self.session_factory = session_factory
        self.transport = transport
        self.settings = settings
        self.intake = intake
        self.calendar = calendar or default_calendar_feed()
        self.clock = clock
        self.start_limiter = SlidingWindowRateLimiter(
            settings.start_attempts_per_window, settings.start_attempt_window_seconds
        )

    # --- dispatch -------------------------------------------------------------------------

    async def handle_update(self, update: dict[str, Any]) -> None:
        if "callback_query" in update:
            await self._handle_callback(update["callback_query"])
            return
        message = update.get("message")
        if not isinstance(message, dict):
            return
        text_value = message.get("text")
        chat = message.get("chat") or {}
        sender = message.get("from") or {}
        if sender.get("is_bot"):
            return
        if (
            self.intake
            and isinstance(text_value, str)
            and (
                not text_value.startswith("/")
                or message.get("forward_origin")
                or text_value.split("@", 1)[0].lower() in ("/import_on", "/import_off")
            )
        ):
            async with self.session_factory() as session:
                result = await self.intake.accept(session, message)
            if result:
                await self._send(chat["id"], Reply(result))
            return
        if (
            not isinstance(text_value, str)
            or not text_value.startswith("/")
            or sender.get("is_bot")
        ):
            if chat.get("type") == "private" and isinstance(text_value, str):
                await self._send(chat["id"], Reply("Используйте команды. /help — справка."))
            return
        command, _, argument = text_value.partition(" ")
        command = command[1:].split("@", 1)[0].lower()
        if chat.get("type") != "private":
            # Never render an owner-specific command response in a group.
            await self._send(chat["id"], Reply(PRIVATE_ONLY_TEXT))
            return
        reply = await self.execute(
            command, argument.strip(), int(sender["id"]), int(chat["id"]), sender.get("username")
        )
        await self._send(int(chat["id"]), reply)

    async def execute(
        self,
        command: str,
        argument: str,
        telegram_user_id: int,
        chat_id: int,
        username: str | None = None,
    ) -> Reply:
        if command == "start" and argument:
            return await self._start(argument, telegram_user_id, chat_id, username)
        if command == "help":
            return Reply(HELP_TEXT)
        async with self.session_factory() as session:
            link_record = await self._authorized_link(session, telegram_user_id, chat_id)
            if link_record is None:
                return Reply(NOT_LINKED_TEXT)
            settings = await NotificationSettingsService(session).get(
                link_record.organization_id, link_record.owner_id
            )
            handlers = {
                "start": self._welcome,
                "status": self._status,
                "important": self._important,
                "summary": self._summary,
                "today": self._today,
                "settings": self._settings_reply,
                "mute": self._mute_menu,
                "unlink": self._unlink_menu,
            }
            handler = handlers.get(command)
            if handler is None:
                return Reply("Неизвестная команда. /help — список команд.")
            return await handler(session, link_record, settings)

    async def _start(self, token: str, telegram_user_id: int, chat_id: int, username) -> Reply:
        if not self.start_limiter.allow(str(telegram_user_id)):
            return Reply("Слишком много попыток подключения. Попробуйте позже.")
        async with self.session_factory() as session:
            outcome = await TelegramLinkService(
                session,
                token_ttl=timedelta(seconds=self.settings.link_token_ttl_seconds),
                pending_ttl=timedelta(seconds=self.settings.pending_link_ttl_seconds),
            ).consume_start(
                token,
                telegram_user_id=telegram_user_id,
                chat_id=chat_id,
                chat_type="private",
                username=username,
                now=self.clock(),
            )
        return Reply(start_reply(outcome))

    @staticmethod
    async def _authorized_link(
        session: AsyncSession, telegram_user_id: int, chat_id: int
    ) -> TelegramLink | None:
        found = await TelegramLinkService(session).active_link_for_telegram_user(telegram_user_id)
        if found is None or found.chat_id != chat_id:
            return None
        from copilot_api.core.config import Settings
        from copilot_api.infrastructure.database.models import User
        from copilot_api.services.control import SystemPolicy, active

        core = Settings()
        if core.deployment_profile != "legacy":
            owner = await session.get(User, found.owner_id)
            if (
                not owner
                or not owner.is_active
                or not active(
                    "telegram", (await session.get(SystemPolicy, 1)).config, owner.preferences, core
                )
            ):
                return None
        return found

    def _context(self, settings: NotificationSettings) -> RenderContext:
        return RenderContext(
            content_mode=ContentMode(settings.content_mode),
            timezone=settings.timezone,
            web_url=self.settings.web_url(""),
        )

    # --- commands --------------------------------------------------------------------------

    async def _welcome(self, session, link_record, settings) -> Reply:
        return Reply("Telegram подключен к AI Executive Co-pilot.\n\n" + HELP_TEXT)

    async def _status(self, session, link_record, settings) -> Reply:
        reader = EventReader(session)
        integrations = await reader.integrations(link_record.organization_id, link_record.owner_id)
        now = self.clock()
        lines = ["<b>Состояние</b>", "Telegram: подключен ✅"]
        if integrations:
            for connection in integrations:
                label = STATUS_LABELS.get(connection.status, connection.status.lower())
                synced = (
                    f", синхронизация {local_now(settings.timezone, connection.last_sync_at):%d.%m %H:%M}"
                    if connection.last_sync_at
                    else ""
                )
                lines.append(f"{h(provider_label(connection.provider))}: {h(label)}{synced}")
        else:
            lines.append("Интеграции: не подключены")
        calendar = await self.calendar.snapshot(
            session, link_record.organization_id, link_record.owner_id, now, now
        )
        if not calendar.available:
            lines.append("Календарные уведомления: " + h(calendar.reason or "недоступны"))
        if settings.muted_until and settings.muted_until > now:
            lines.append(
                f"Уведомления: выключены до {local_now(settings.timezone, settings.muted_until):%d.%m %H:%M}"
            )
        else:
            lines.append("Уведомления: включены")
        lines.append(f"Содержимое: {h(content_mode_label(ContentMode(settings.content_mode)))}")
        lines.append(link(self.settings.web_url("/integrations"), "Интеграции в веб-приложении"))
        return Reply("\n".join(lines))

    async def _important(self, session, link_record, settings) -> Reply:
        items = await EventReader(session).top(
            link_record.organization_id,
            link_record.owner_id,
            min_score=settings.min_score,
            limit=IMPORTANT_LIMIT,
        )
        if not items:
            return Reply(f"Событий с оценкой от {settings.min_score} нет.")
        context = self._context(settings)
        blocks = [event_block(item, context, numbered=index) for index, item in enumerate(items, 1)]
        return Reply("⭐ <b>Самые важные события</b>\n\n" + "\n\n".join(blocks))

    async def _summary(self, session, link_record, settings) -> Reply:
        data = await DigestService(session, self.calendar).build(
            link_record.organization_id, link_record.owner_id, settings, "morning", self.clock()
        )
        return Reply(render_digest(data, self._context(settings), title="📋 <b>Сводка</b>"))

    async def _today(self, session, link_record, settings) -> Reply:
        now = self.clock()
        start, end = local_day_bounds(settings.timezone, now)
        items = await EventReader(session).received_between(
            link_record.organization_id, link_record.owner_id, start, end
        )
        context = self._context(settings)
        lines = [f"📅 <b>Сегодня, {local_now(settings.timezone, now):%d.%m}</b>"]
        if items:
            lines.append(f"Писем с анализом: {len(items)}")
            lines.extend(event_block(item, context, numbered=i) for i, item in enumerate(items, 1))
        else:
            lines.append("Сегодня новых проанализированных писем нет.")
        # Deadlines are flagged by RC4 up to 72 hours ahead; meetings are shown for today only.
        calendar = await self.calendar.snapshot(
            session,
            link_record.organization_id,
            link_record.owner_id,
            start,
            max(end, now + timedelta(hours=72)),
        )
        lines.append("")
        lines.extend(render_agenda(calendar, context, meetings_until=end))
        return Reply("\n".join(lines))

    def _settings_keyboard(self, settings: NotificationSettings) -> InlineKeyboard:
        modes = tuple(
            InlineButton(
                ("• " if settings.content_mode == mode.value else "") + label, f"mode:{mode.value}"
            )
            for mode, label in (
                (ContentMode.MINIMAL, "Минимум"),
                (ContentMode.STANDARD, "Стандарт"),
                (ContentMode.EXTENDED, "Расширенный"),
            )
        )
        toggles = [
            InlineButton(f"{'✅' if getattr(settings, field) else '⬜'} {label}", f"toggle:{key}")
            for key, (field, label) in TOGGLES.items()
        ]
        return InlineKeyboard(
            (
                modes,
                tuple(toggles[:2]),
                tuple(toggles[2:]),
                (InlineButton("Все настройки", url=self.settings.web_url("/notifications")),),
            )
        )

    def _settings_text(self, settings: NotificationSettings) -> str:
        quiet = (
            f"{settings.quiet_start}–{settings.quiet_end}"
            if settings.quiet_hours_enabled
            else "выключен"
        )
        return "\n".join(
            [
                "⚙️ <b>Настройки уведомлений</b>",
                f"Содержимое: {h(content_mode_label(ContentMode(settings.content_mode)))}",
                f"Минимальная оценка: {settings.min_score}",
                f"Часовой пояс: {h(settings.timezone)}",
                f"Утренний дайджест: {settings.morning_digest_time if settings.morning_digest_enabled else 'выключен'}",
                f"Вечерняя сводка: {settings.evening_summary_time if settings.evening_summary_enabled else 'выключена'}",
                f"Период тишины: {quiet}",
            ]
        )

    async def _settings_reply(self, session, link_record, settings) -> Reply:
        return Reply(self._settings_text(settings), self._settings_keyboard(settings))

    async def _mute_menu(self, session, link_record, settings) -> Reply:
        keyboard = InlineKeyboard(
            (
                (InlineButton("1 час", "mute:60"), InlineButton("4 часа", "mute:240")),
                (InlineButton("До 08:00", "mute:morning"), InlineButton("Включить", "mute:off")),
            )
        )
        return Reply(
            "🔕 Отключить уведомления на время? Отложенные уведомления придут позже.", keyboard
        )

    async def _unlink_menu(self, session, link_record, settings) -> Reply:
        keyboard = InlineKeyboard(
            ((InlineButton("Да, отключить", "unlink:yes"), InlineButton("Отмена", "unlink:no")),)
        )
        return Reply(
            "Отключить Telegram от AI Executive Co-pilot? Уведомления перестанут приходить, "
            "неотправленные будут отменены.",
            keyboard,
        )

    # --- callbacks -------------------------------------------------------------------------

    async def _handle_callback(self, callback: dict[str, Any]) -> None:
        callback_id = str(callback.get("id", ""))
        sender = callback.get("from") or {}
        message = callback.get("message") or {}
        chat = message.get("chat") or {}
        data = str(callback.get("data") or "")
        if chat.get("type") != "private" or "id" not in sender:
            await self._answer(callback_id, PRIVATE_ONLY_TEXT)
            return
        chat_id, message_id = int(chat["id"]), int(message.get("message_id", 0))
        async with self.session_factory() as session:
            link_record = await self._authorized_link(session, int(sender["id"]), chat_id)
            if link_record is None:
                await self._answer(callback_id, "Telegram не подключен.")
                return
            reply, notice = await self._apply_callback(session, link_record, data)
        await self._answer(callback_id, notice)
        if reply is not None and message_id:
            try:
                await self.transport.edit_message_text(
                    chat_id, message_id, reply.text, reply.keyboard
                )
            except TelegramError as error:
                logger.warning("Telegram edit failed: %s", type(error).__name__)

    async def _apply_callback(
        self, session: AsyncSession, link_record: TelegramLink, data: str
    ) -> tuple[Reply | None, str]:
        service = NotificationSettingsService(session)
        org, owner = link_record.organization_id, link_record.owner_id
        action, _, value = data.partition(":")
        if action == "mode" and value in ContentMode.__members__:
            current = await service.get(org, owner)
            updated = await service.save(
                org,
                owner,
                NotificationSettingsUpdate(**{**_editable(current), "content_mode": value}),
            )
            return Reply(
                self._settings_text(updated), self._settings_keyboard(updated)
            ), "Сохранено"
        if action == "toggle" and value in TOGGLES:
            field = TOGGLES[value][0]
            current = await service.get(org, owner)
            values = _editable(current)
            values[field] = not values[field]
            updated = await service.save(org, owner, NotificationSettingsUpdate(**values))
            return Reply(
                self._settings_text(updated), self._settings_keyboard(updated)
            ), "Сохранено"
        if action == "mute":
            current = await service.get(org, owner)
            if value == "off":
                await service.set_mute(org, owner, None)
                return Reply("🔔 Уведомления включены."), "Уведомления включены"
            if value == "morning":
                local = local_now(current.timezone, self.clock())
                target = datetime.combine(local.date(), time(8, 0), tzinfo=local.tzinfo)
                if target <= local:
                    target += timedelta(days=1)
                updated = await service.set_mute(org, owner, target.astimezone(UTC))
            elif value in ("60", "240"):
                updated = await service.set_mute(
                    org, owner, self.clock() + timedelta(minutes=int(value))
                )
            else:
                return None, "Неизвестное действие"
            until = local_now(updated.timezone, updated.muted_until)
            return Reply(f"🔕 Уведомления выключены до {until:%d.%m %H:%M}."), "Готово"
        if action == "unlink":
            if value == "yes":
                await TelegramLinkService(session).unlink(org, owner, reason="telegram_unlink")
                return Reply(
                    "Telegram отключен. Подключить снова можно в веб-приложении."
                ), "Отключено"
            return Reply("Отключение отменено."), "Отменено"
        return None, "Неизвестное действие"

    async def _answer(self, callback_id: str, text: str | None) -> None:
        if not callback_id:
            return
        try:
            await self.transport.answer_callback_query(callback_id, text)
        except TelegramError as error:
            logger.warning("Telegram callback answer failed: %s", type(error).__name__)

    async def _send(self, chat_id: int, reply: Reply) -> None:
        try:
            await self.transport.send_message(chat_id, reply.text, reply.keyboard)
        except TelegramError as error:
            logger.warning("Telegram reply failed: %s", type(error).__name__)


def _editable(settings: NotificationSettings) -> dict[str, Any]:
    return settings.model_dump(exclude={"muted_until"})


POLLER_LOCK_KEY = "copilot:telegram:poller"


class TelegramPoller:
    """Single long-polling consumer guarded by a PostgreSQL session advisory lock.

    The offset is committed after each update, so a restart neither skips nor re-reads
    confirmed updates; an update interrupted mid-processing may be handled twice.
    """

    def __init__(
        self,
        engine: AsyncEngine,
        session_factory: async_sessionmaker[AsyncSession],
        transport: TelegramTransport,
        bot: BotService,
        settings: TelegramSettings,
        sleep: Callable[[float], Any] = asyncio.sleep,
    ) -> None:
        self.engine = engine
        self.session_factory = session_factory
        self.transport = transport
        self.bot = bot
        self.settings = settings
        self.sleep = sleep

    async def load_offset(self) -> int | None:
        async with self.session_factory() as session:
            state = await session.get(TelegramBotState, 1)
            return state.last_update_id + 1 if state and state.last_update_id is not None else None

    async def save_offset(self, update_id: int) -> None:
        async with self.session_factory() as session:
            await session.execute(
                insert(TelegramBotState)
                .values(id=1, last_update_id=update_id)
                .on_conflict_do_update(
                    index_elements=["id"],
                    set_={"last_update_id": update_id, "updated_at": datetime.now(UTC)},
                    where=(TelegramBotState.last_update_id.is_(None))
                    | (TelegramBotState.last_update_id < update_id),
                )
            )
            await session.commit()

    async def poll_once(self, offset: int | None) -> int | None:
        from copilot_api.core.config import Settings
        from copilot_api.services.control import SystemPolicy, lock

        if Settings().deployment_profile != "legacy":
            from fastapi import HTTPException

            enabled = False
            async with self.session_factory() as session:
                try:
                    await lock(session)
                except HTTPException:
                    pass
                else:
                    enabled = "telegram" in (await session.get(SystemPolicy, 1)).config.get(
                        "enabled", []
                    )
                    if enabled:
                        offset = await self._poll_enabled(offset)
            # Give pending policy changes a turn between long polls.
            await self.sleep(0.5 if enabled else 5)
            return offset
        return await self._poll_enabled(offset)

    async def _poll_enabled(self, offset):
        updates = await self.transport.get_updates(offset, self.settings.poll_timeout_seconds)
        for update in sorted(updates, key=lambda item: int(item["update_id"])):
            update_id = int(update["update_id"])
            try:
                await self.bot.handle_update(update)
            except Exception as error:  # noqa: BLE001 - one bad update must not stop the bot
                logger.error("Telegram update handling failed: %s", type(error).__name__)
            await self.save_offset(update_id)
            offset = update_id + 1
        return offset

    async def run_forever(self) -> None:
        async with self.engine.connect() as lock_connection:
            while not (
                await lock_connection.execute(
                    text("SELECT pg_try_advisory_lock(hashtext(:key))"), {"key": POLLER_LOCK_KEY}
                )
            ).scalar_one():
                logger.info("Another Telegram poller is active; waiting.")
                await lock_connection.commit()
                await self.sleep(30)
            await lock_connection.commit()
            offset = await self.load_offset()
            failures = 0
            while True:
                try:
                    offset = await self.poll_once(offset)
                    failures = 0
                except asyncio.CancelledError:
                    raise
                except TelegramRetryAfter as error:
                    await self.sleep(error.retry_after)
                except TelegramConflict:
                    logger.error("Telegram getUpdates conflict: webhook or another poller.")
                    await self.sleep(30)
                except (TelegramNetworkError, TelegramError) as error:
                    failures += 1
                    logger.warning("Telegram polling failed: %s", type(error).__name__)
                    await self.sleep(min(60, 2**failures))

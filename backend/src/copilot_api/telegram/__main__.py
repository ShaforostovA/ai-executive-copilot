"""`python -m copilot_api.telegram {bot|worker|all}` — the separate telegram-service process."""

import argparse
import asyncio
import logging
import signal
import sys

from copilot_api.core.config import get_settings
from copilot_api.infrastructure.database.engine import (
    create_database_engine,
    create_session_factory,
)
from copilot_api.notifications.worker import NotificationDispatcher, NotificationWorker
from copilot_api.telegram.bot import BOT_COMMANDS, BotService, TelegramPoller
from copilot_api.telegram.intake import MessageIntake
from copilot_api.telegram.settings import ensure_allowed_for_environment, get_telegram_settings
from copilot_api.telegram.transport import (
    HttpTelegramTransport,
    MockTelegramTransport,
    TelegramError,
)

logger = logging.getLogger("copilot_api.telegram")


async def run(mode: str) -> int:
    core = get_settings()
    telegram = get_telegram_settings()
    ensure_allowed_for_environment(telegram, core.environment)
    if not telegram.enabled:
        logger.error("COPILOT_TELEGRAM_TRANSPORT=disabled; nothing to run.")
        return 2
    engine = create_database_engine(core, application_name="copilot-telegram-" + mode)
    session_factory = create_session_factory(engine)
    if telegram.transport == "live":
        token = telegram.bot_token.get_secret_value() if telegram.bot_token else ""
        transport = HttpTelegramTransport(
            token,
            base_url=str(telegram.api_base_url),
            timeout_seconds=telegram.request_timeout_seconds,
            poll_timeout_seconds=telegram.poll_timeout_seconds,
        )
    else:
        transport = MockTelegramTransport(session_factory)
    tasks: list[asyncio.Task] = []
    try:
        if mode in ("bot", "all"):
            if telegram.transport == "live" and core.deployment_profile == "legacy":
                try:
                    await transport.set_my_commands(BOT_COMMANDS)
                except TelegramError as error:
                    logger.warning("setMyCommands failed: %s", type(error).__name__)
            bot = BotService(
                session_factory,
                transport,
                telegram,
                intake=MessageIntake(core, transport, telegram.transport, telegram.bot_username),
            )
            poller = TelegramPoller(engine, session_factory, transport, bot, telegram)
            if telegram.transport == "live":
                tasks.append(asyncio.create_task(poller.run_forever(), name="telegram-poller"))
            else:
                logger.info("Mock transport: polling disabled, use /api/v1/telegram/mock/start.")
        if mode in ("worker", "all"):
            dispatcher = NotificationDispatcher(session_factory, transport, telegram)
            worker = NotificationWorker(session_factory, dispatcher, telegram)
            tasks.append(asyncio.create_task(worker.run_forever(), name="notification-worker"))
        if not tasks:
            return 0
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for signal_number in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(signal_number, stop.set)
            except (NotImplementedError, RuntimeError):  # Windows
                pass
        waiter = asyncio.create_task(stop.wait())
        done, _ = await asyncio.wait([*tasks, waiter], return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            if task is not waiter and task.exception() is not None:
                logger.error("Telegram service task failed: %s", type(task.exception()).__name__)
                return 1
        return 0
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        close = getattr(transport, "aclose", None)
        if close is not None:
            await close()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="python -m copilot_api.telegram")
    parser.add_argument("mode", choices=("bot", "worker", "all"))
    arguments = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        sys.exit(asyncio.run(run(arguments.mode)))
    except KeyboardInterrupt:
        sys.exit(0)


if __name__ == "__main__":
    main()

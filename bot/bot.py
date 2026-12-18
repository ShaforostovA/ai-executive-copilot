import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from dotenv import load_dotenv

# Загружаем переменные из файла .env
load_dotenv()
BOT_TOKEN = os.getenv("BOT_TOKEN")

if not BOT_TOKEN:
    raise ValueError("Ошибка: не найден BOT_TOKEN в файле .env")

# Включаем логирование для отслеживания работы в терминале
logging.basicConfig(level=logging.INFO)

bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()


@dp.message(CommandStart())
async def cmd_start(message: Message):
    user_name = message.from_user.first_name or "Руководитель"
    await message.answer(
        f"Привет, {user_name}! 👋\n\n"
        "Я — **AI Executive Co-pilot**, твой персональный AI-ассистент.\n"
        "Сейчас я работаю в режиме демо-заглушки.\n\n"
        "Скоро я смогу:\n"
        "• Формировать утренний дашборд «Что требует внимания»\n"
        "• Делать дайджесты Яндекс Почты и чатов Telegram\n"
        "• Планировать встречи в Яндекс Календаре\n"
        "• Выделять задачи (action items) из совещаний\n\n"
        "Нажми /help, чтобы посмотреть доступные команды.",
        parse_mode="Markdown",
    )


@dp.message(Command("help"))
async def cmd_help(message: Message):
    await message.answer(
        "📌 **Справка по командам AI Executive Co-pilot:**\n\n"
        "/start — Запустить бота и посмотреть приветствие\n"
        "/help — Показать эту справку\n\n"
        "⚙️ *Статус системы:* MVP в разработке (Итерация 1). "
        "Интеграции с Яндекс Почтой, Календарём и GigaChat API находятся в процессе подключения.",
        parse_mode="Markdown",
    )


async def main():
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

# Telegram adapters placeholder

В MVP предусмотрен aiogram 3.x через входной webhook FastAPI, сохранение update и обработку в фоне.
Bot API не читает произвольную историю личных переписок пользователя. Клиентский MTProto — отдельный PoC.
Действующие Telegram API-токены и `.session` файлы в Git не помещать.

## Быстрый запуск (заглушка)
1. Создайте виртуальное окружение: `python -m venv venv` и активируйте его.
2. Установите зависимости: `pip install -r requirements.txt`
3. Скопируйте `.env.example` в `.env` и укажите свой `BOT_TOKEN`.
4. Запустите бота: `python bot.py`

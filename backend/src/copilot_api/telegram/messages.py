"""User-facing bot texts (Russian). HTML parse mode: dynamic values must be escaped."""

from html import escape

from copilot_api.telegram.linking import StartOutcome

HELP_TEXT = (
    "<b>AI Executive Co-pilot</b> — уведомления и сводки из вашего рабочего пространства.\n\n"
    "/import_on — разрешить сохранение текста и анализ AI для этого чата\n"
    "/import_off — прекратить импорт\n"
    "/status — состояние подключения и интеграций\n"
    "/important — самые важные события\n"
    "/summary — краткая сводка\n"
    "/today — что пришло сегодня\n"
    "/settings — настройки уведомлений\n"
    "/mute — временно отключить уведомления\n"
    "/unlink — отключить Telegram\n\n"
    "Полный текст писем в Telegram не отправляется."
)

NOT_LINKED_TEXT = (
    "Telegram еще не подключен к AI Executive Co-pilot.\n"
    "Откройте веб-приложение → Интеграции → Telegram и нажмите «Подключить»."
)

PRIVATE_ONLY_TEXT = "Бот работает только в личном чате."


def start_reply(outcome: StartOutcome) -> str:
    if outcome is StartOutcome.PENDING_CREATED:
        return (
            "Запрос на подключение получен.\n"
            "Вернитесь в веб-приложение AI Executive Co-pilot и подтвердите подключение "
            "этого Telegram-аккаунта. Пока подтверждения нет, уведомления не отправляются."
        )
    if outcome is StartOutcome.NOT_PRIVATE_CHAT:
        return PRIVATE_ONLY_TEXT
    return (
        "Код подключения недействителен или устарел.\n"
        "Создайте новую ссылку в веб-приложении: Интеграции → Telegram."
    )


def html(value: object) -> str:
    return escape(str(value), quote=False)

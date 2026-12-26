"""Policy shared by HTTP handlers and supervised workers. One heavy slot per database."""

import json
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from pathlib import Path

from fastapi import HTTPException
from pydantic import SecretStr
from sqlalchemy import text

from copilot_api.infrastructure.credentials import CredentialCipher, CredentialEncryptionError
from copilot_api.infrastructure.database.models import SystemPolicy, User

vault = ContextVar("provider_secret", default=None)


def key_for(provider):
    return (vault.get() or {}).get(provider)


# title, purpose, prerequisites, provider/task boundary
CATALOG = {
    "mail": ("Яндекс Почта", "Получать письма из выбранных папок", (), "IMAP"),
    "calendar": ("Яндекс Календарь", "Читать события через CalDAV", (), "CalDAV"),
    "telegram": ("Telegram", "Принимать сообщения привязанного бота", (), "Bot API"),
    "mail_auto": (
        "Автосинхронизация почты",
        "Проверять новые письма по расписанию",
        ("mail",),
        "IMAP",
    ),
    "calendar_auto": (
        "Автосинхронизация календаря",
        "Обновлять события в фоне",
        ("calendar",),
        "CalDAV",
    ),
    "notifications": ("Уведомления", "Доставлять выбранные напоминания", ("telegram",), "Bot API"),
    "morning": ("Утренний дайджест", "Сводка на начало дня", ("notifications",), "Bot API"),
    "evening": ("Вечерний дайджест", "Сводка по итогам дня", ("notifications",), "Bot API"),
    "external": (
        "Внешние AI-провайдеры",
        "Разрешать облачную обработку только с согласием",
        (),
        "HTTPS",
    ),
    "local": ("Локальные модели", "Обработка на вычислительном узле", (), "worker"),
    "mail_ai": ("AI-анализ почты", "Приоритеты и сроки в письмах", ("mail", "external"), "text"),
    "calendar_ai": (
        "AI-анализ календаря",
        "Анализ описаний событий",
        ("calendar", "external"),
        "text",
    ),
    "planner": ("AI-планировщик", "Разбирать запрос о встрече", ("calendar", "external"), "text"),
    "vectors": ("Векторизация", "Преобразовывать текст в векторы", (), "embedding"),
    "memory": ("Долговременная память", "Хранить индекс источников", ("vectors",), "Qdrant"),
    "search": ("Семантический поиск", "Искать по смыслу", ("memory",), "Qdrant"),
    "assistant": (
        "AI-ассистент",
        "Отвечать со ссылками на источники",
        ("search", "external"),
        "text",
    ),
    "speech": ("Распознавание речи", "Расшифровывать загруженные записи", (), "stt"),
    "minutes": ("Протоколы", "Готовить резюме и решения", ("speech", "external"), "text"),
    "actions": ("Поручения", "Извлекать сроки и ответственных в протокол", ("minutes",), "text"),
}
CHOICES = {
    "text": ("disabled", "gigachat"),
    "embedding": ("disabled", "e5_small", "gigachat", "compute"),
    "stt": ("disabled", "faster_whisper", "speechkit", "compute"),
}
HEAVY = {"speech", "local", "vectors", "memory", "assistant", "search", "minutes", "actions"}
LOCK = 23122601
SLOT = 23122602


def sample(settings):
    try:
        m = json.loads(settings.host_metrics_path.read_text())
        if not 0 <= time.time() - m["timestamp"] <= 20 or len(m["history"]) < 3:
            return None
        values = {
            k: m[k]
            for k in (
                "timestamp",
                "cpus",
                "cpu",
                "average",
                "peak",
                "memory",
                "available",
                "swap",
                "swap_free",
                "disk",
                "disk_free",
                "paused_until",
            )
        }
        if not all(
            isinstance(v, (float, int)) and v >= 0 for v in [*values.values(), *m["history"]]
        ):
            return None
        values["history"] = m["history"][-12:]
        return values
    except (OSError, ValueError, TypeError, KeyError):
        return None


def cgroup():
    result = {}
    for key in ("memory.max", "memory.current", "cpu.max", "memory.peak"):
        try:
            result[key] = Path("/sys/fs/cgroup", key).read_text().strip()
        except OSError:
            pass
    return result


def admission(s, m, key, enabled):
    heavy = key in HEAVY
    if not m:
        return ("UNKNOWN", "Нет свежих метрик хоста. Проверьте copilot-metrics.service.")
    if m["paused_until"] > time.time() or m["average"] >= 90:
        return ("BLOCKED", "Пауза из-за нагрузки CPU. Дождитесь стабилизации.")
    if m["disk_free"] < s.disk_reserve_mib:
        return ("BLOCKED", "Исчерпан резерв диска. Перенесите архивы.")
    # Budget ceilings for the base stack, never estimates of model consumption.
    available = min(
        m["available"] - 256,
        m["memory"] - s.os_reserve_mib - (896 if s.deployment_profile == "lite" else 1152),
    )
    if available <= 0:
        return ("BLOCKED", "Недостаточный резерв памяти для ОС и базы.")
    active = (set(enabled) | {key}) & HEAVY
    if heavy and s.deployment_profile == "lite" and key == "local":
        return ("BLOCKED", "Для локальных моделей нужен отдельный узел.")
    limits = s.module_limits
    if heavy and any(
        not all(limits.get(k, {}).get(n, 0) > 0 for n in ("ram", "disk", "cpu")) for k in active
    ):
        return ("UNKNOWN", "Нет испытанного профиля пиковых затрат. Задайте лимиты после замеров.")
    if heavy:
        cap = cgroup()
        if cap.get("memory.max", "").isdigit() and key not in {
            "speech",
            "local",
            "minutes",
            "actions",
        }:
            available = min(
                available, (int(cap["memory.max"]) - int(cap["memory.current"])) // 1048576
            )
        for field, budget, unit in (
            ("ram", available, "MiB RAM"),
            ("disk", m["disk_free"] - s.disk_reserve_mib, "MiB диска"),
            ("cpu", (100 - m["average"]) * m["cpus"], "% ядра"),
        ):
            need = sum(limits[k][field] for k in active)
            if need > budget:
                return (
                    "BLOCKED",
                    f"Необходимо {need} {unit}, доступно {int(budget)}. Перенесите обработку на другой узел.",
                )
    if m["peak"] >= 90 or m["average"] >= 70 or available < 192:
        return ("WARNING", "Малый запас ресурсов. Вероятно замедление.")
    return ("ALLOWED", "Резерв сохранён")


def dependencies(key, cfg):
    deps = list(CATALOG[key][2])
    if key in {"vectors", "speech"}:
        value = cfg.get(CATALOG[key][3], "disabled")
        if value in ("gigachat", "speechkit"):
            deps.append("external")
        if value in ("e5_small", "faster_whisper"):
            deps.append("local")
    return deps


def reason(key, cfg, s):
    task = CATALOG[key][3]
    choice = cfg.get(task, "disabled")
    if task in CHOICES and choice == "disabled":
        return "Выберите провайдера в разделе ИИ."
    if key in {"mail", "calendar"}:
        try:
            CredentialCipher(s.credential_encryption_key)
        except CredentialEncryptionError:
            return "Проверьте исходный CREDENTIAL_ENCRYPTION_KEY в защищённой копии. Не создавайте новый ключ."
    if key in ("mail", "calendar") and (
        s.yandex_imap_host == "127.0.0.1"
        if key == "mail"
        else "127.0.0.1" in str(s.calendar_caldav_base_url)
    ):
        return "Сеть Яндекса закрыта. Владелец сервера запускает ClosedVps.ps1 -Action EnableYandexRead после обновления. Затем разрешите модуль здесь."
    if (
        key == "mail_auto"
        and not s.yandex_auto_sync_enabled
        or key == "calendar_auto"
        and not s.calendar_auto_sync_enabled
    ):
        return "Включите фоновый планировщик в конфигурации сервера."
    if (
        key == "external"
        and s.environment == "production"
        and s.deployment_profile == "lite"
        and not s.gigachat_enabled
        and s.managed_stt != "speechkit"
        and not s.semantic_enabled
    ):
        return "В закрытом LITE облачные службы отключены. Нужен отдельный профиль с разрешённым провайдером и лимитами."
    if task == "Bot API" and not s.managed_telegram:
        return "Подготовьте Telegram worker с контролем доступа."
    if task == "text" and (
        not s.gigachat_enabled
        or not (s.gigachat_credentials or cfg.get("keys", {}).get("gigachat"))
    ):
        return "Подготовьте GigaChat и лимиты на сервере."
    if key == "assistant" and not s.assistant_enabled:
        return "Подготовьте сервер ассистента."
    if task in ("embedding", "Qdrant") and (
        not s.semantic_enabled or cfg.get("embedding") != s.semantic_embedding_provider
    ):
        return "Подготовьте Qdrant и совместимый индекс. Переиндексация только вручную."
    if key in {"minutes", "actions"}:
        from copilot_api.transcription.settings import TranscriptionSettings

        if TranscriptionSettings().minutes_extractor != "gigachat":
            return "Настройте обработчик протоколов на сервере."
    if key == "speech" and choice == "speechkit":
        from copilot_api.transcription.settings import TranscriptionSettings

        stt = TranscriptionSettings()
        if (
            not cfg.get("keys", {}).get("speechkit")
            or not stt.speechkit_daily_chunks
            or not stt.speechkit_org_daily_chunks
        ):
            return "Добавьте ключ SpeechKit и установите серверные лимиты."
    if key == "speech" and choice != s.managed_stt:
        return "Подготовьте worker с выбранным провайдером."
    if key == "local" and s.deployment_profile == "lite":
        return "Перенесите обработку на COMPUTE."
    return ""


def personal_pause(key, prefs, s):
    return key in prefs.get("paused", []) or (
        key in {"mail_auto", "calendar_auto"}
        and s.yandex_relay
        and key not in prefs.get("automatic", [])
    )


def active(key, cfg, prefs, s):
    return (
        key in cfg.get("enabled", [])
        and not personal_pause(key, prefs, s)
        and (key != "external" or prefs.get("consent"))
        and not reason(key, cfg, s)
        and all(active(dep, cfg, prefs, s) for dep in dependencies(key, cfg))
    )


async def eligible_owners(db, core, module):
    """Filter before leasing. A pause must not consume a worker attempt."""
    from sqlalchemy import select

    cfg = (await db.get(SystemPolicy, 1, populate_existing=True)).config
    if not active(module, cfg, {"consent": True}, core):
        return None
    verdict, _ = admission(core, sample(core), module, cfg.get("enabled", []))
    if verdict != "ALLOWED":
        return None
    deps = {module}
    while more := {d for k in deps for d in dependencies(k, cfg)} - deps:
        deps.update(more)
    owners = select(User.id).where(User.is_active)
    for key in sorted(deps):
        owners = owners.where(~User.preferences.contains({"paused": [key]}))
    if "external" in deps:
        owners = owners.where(User.preferences.contains({"consent": True}))
    return owners


async def visible(db, settings, principal, key):
    if settings.deployment_profile == "legacy":
        return True
    owner = await db.get(User, principal.user_id)
    cfg = (await db.get(SystemPolicy, 1)).config
    return bool(
        owner
        and owner.is_active
        and owner.organization_id == principal.organization_id
        and active(key, cfg, owner.preferences, settings)
    )


async def lock(db, slot=False, write=False):
    for value, shared in [(LOCK, not write), *([(SLOT, False)] if slot else [])]:
        q = (
            "SELECT pg_try_advisory_xact_lock_shared(:id)"
            if shared
            else "SELECT pg_try_advisory_xact_lock(:id)"
        )
        if not await db.scalar(text(q), {"id": value}):
            raise HTTPException(409, "Выполняется операция. Повторите после её завершения.")


def required(path, method):
    if method == "DELETE":
        return None
    if path.startswith("/integrations/") and not path.endswith("/scheduler"):
        return "calendar" if "/calendar/" in path else "mail"
    if method == "GET":
        return None
    if path.startswith("/telegram/"):
        return "telegram"
    if path == "/notifications/test":
        return "notifications"
    if path.startswith("/calendar/planner/"):
        return "planner" if path.endswith("/intent") else "calendar"
    if path == "/analysis/run":
        return "mail_ai"
    if path == "/assistant/chat":
        return "assistant"
    if path.startswith("/semantic/"):
        return "memory" if path.endswith("/index") else "search"
    if path.startswith("/meetings/") and method in ("POST", "PUT"):
        if path.endswith("/regenerate"):
            return "minutes"
        if path.endswith(("/recordings", "/content", "/retry", "/retranscribe")):
            return "speech"
    return None


@asynccontextmanager
async def permit(factory, s, owner, key):
    if s.deployment_profile == "legacy":
        yield None
        return
    async with factory() as db:
        await lock(db, slot=True)
        user = await db.get(User, owner)
        cfg = (await db.get(SystemPolicy, 1)).config
        if not user or not user.is_active or not active(key, cfg, user.preferences, s):
            raise HTTPException(
                403,
                "Модуль недоступен. Откройте Настройки → Интеграции и проверьте разрешение сервера и личные настройки.",
                headers={"X-Module-Blocked": "1"},
            )
        verdict, why = admission(s, sample(s), key, cfg.get("enabled", []))
        if (
            verdict == "BLOCKED"
            or verdict == "UNKNOWN"
            and key in HEAVY
            or verdict == "WARNING"
            and key.endswith("_auto")
        ):
            await db.execute(
                text("""insert into control_events(action)
                select :event where not exists (select 1 from control_events
                  where action=:event and created_at>now()-interval '90 seconds')"""),
                {"event": f"throttle.{key}.{verdict}"},
            )
            await db.commit()
            raise HTTPException(503, why)
        allowed = {k for k in CATALOG if active(k, cfg, user.preferences, s)}
        secrets = {}
        if "external" in allowed and not (
            key in {"mail", "mail_auto"}
            and "mail_ai" not in allowed
            or key in {"calendar", "calendar_auto"}
            and "calendar_ai" not in allowed
        ):
            providers = {"gigachat"}
            if key == "speech":
                providers = {"speechkit"}
                if "minutes" in allowed:
                    providers.add("gigachat")
            for provider in providers:
                encrypted = cfg.get("keys", {}).get(provider)
                if encrypted:
                    name, secret = CredentialCipher(
                        s.credential_encryption_key
                    ).decrypt_credentials(encrypted)
                    if name != provider:
                        raise HTTPException(503, "Проверьте реквизиты")
                    secrets[name] = SecretStr(secret)
        token = vault.set(secrets)
        try:
            yield allowed
        finally:
            vault.reset(token)

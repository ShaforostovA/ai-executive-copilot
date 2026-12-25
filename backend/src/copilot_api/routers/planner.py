"""Owner-bound, short-lived meeting proposals. External writes require a separate confirmation."""

import hashlib
from datetime import UTC, date, datetime, time, timedelta
from typing import Annotated, Literal
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.calendar.models import CalendarError
from copilot_api.infrastructure.calendar.yandex_caldav import YandexCalDAVClient
from copilot_api.infrastructure.credentials import CredentialEncryptionError
from copilot_api.infrastructure.database.models import User as Account
from copilot_api.infrastructure.database.repository import (
    AIRequestLimitError,
    PostgresDashboardRepository,
)
from copilot_api.infrastructure.gigachat.errors import GigaChatError
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.infrastructure.gigachat.usage import operation
from copilot_api.routers import calendar
from copilot_api.schemas.auth import Principal
from copilot_api.services.calendar import CalendarIntegrationError, CalendarService
from copilot_api.services.dependencies import get_current_principal, get_db_session
from copilot_api.services.locking import run_owner_integration_lock
from copilot_api.services.work_time import ZONES, Weekdays, boundary

planner_router = APIRouter(prefix="/calendar", tags=["calendar"])

User = Annotated[Principal, Depends(get_current_principal)]
DB = Annotated[AsyncSession, Depends(get_db_session)]


class Intent(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    title: str = Field(min_length=1, max_length=200, pattern=r"^[^\x00-\x1f]+$")
    duration: int = Field(ge=15, le=240)
    first: date
    last: date


class Prompt(BaseModel):
    text: str = Field(min_length=2, max_length=1000)
    zone: str


class Search(Intent):
    zone: str
    buffer: int = Field(default=10, ge=0, le=60)
    work_start: int = Field(default=9, ge=0, le=23)
    work_end: int = Field(default=18, ge=0, le=23)
    start_minute: int = Field(default=0, ge=0, le=59)
    end_minute: int = Field(default=0, ge=0, le=59)
    weekdays: Weekdays = Field(default_factory=lambda: list(range(5)))


class Choice(Search):
    start: AwareDatetime
    calendar_id: str


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirmed: Literal[True]
    version: str = Field(max_length=8192)


def timezone(name: str) -> ZoneInfo:
    if name not in ZONES:
        raise HTTPException(422, "Неизвестный часовой пояс.") from None
    return ZoneInfo(name)


def slots(query: Search, events, now: datetime, exact: datetime | None = None) -> list[datetime]:
    zone = timezone(query.zone)
    if (
        not 0 <= (query.last - query.first).days <= 30
        or (query.work_end, query.end_minute) <= (query.work_start, query.start_minute)
        or len(set(query.weekdays)) != len(query.weekdays)
    ):
        raise HTTPException(422, "Проверьте рабочие часы и период до 31 дня.")
    options = []
    gap = timedelta(minutes=query.buffer)
    for offset in range((query.last - query.first).days + 1):
        day = query.first + timedelta(days=offset)
        if day.weekday() not in query.weekdays:
            continue
        opening = boundary(day, query.work_start, query.start_minute, zone)
        closing = boundary(day, query.work_end, query.end_minute, zone)
        start = exact.astimezone(UTC) if exact else opening
        while opening <= start and start + timedelta(minutes=query.duration) <= closing:
            end = start + timedelta(minutes=query.duration)
            if start > now and not any(
                e.status != "CANCELLED" and e.start_at < end + gap and e.end_at > start - gap
                for e in events
            ):
                options.append(start)
                if len(options) >= 12:
                    return options
            if exact:
                break
            start += timedelta(minutes=15)
    return options


@planner_router.post("/planner/intent")
async def extract(body: Prompt, request: Request, user: User, session: DB) -> Intent:
    settings = request.app.state.settings
    today = datetime.now(timezone(body.zone)).date()
    if not settings.gigachat_enabled:
        raise HTTPException(503, "GigaChat отключён. Заполните параметры вручную.")
    try:
        await PostgresDashboardRepository(session).consume_ai_request(
            user.organization_id,
            user.user_id,
            settings.gigachat_requests_per_minute,
            settings.gigachat_daily_request_limit,
        )
        with operation(user.organization_id, user.user_id, "planner"):
            async with GigaChatProvider(settings) as provider:
                raw = await provider.structured_reply(
                    f"Сегодня {today}. Извлеки только цель встречи (title), длительность в минутах (duration), первую и последнюю допустимые даты (first, last). Если не указано, 30 минут и ближайшие 7 дней. Ничего не бронируй.",
                    body.text,
                    Intent.model_json_schema(),
                )
        return Intent.model_validate_json(raw)
    except AIRequestLimitError:
        raise HTTPException(429, "Лимит AI исчерпан.") from None
    except (GigaChatError, ValidationError):
        raise HTTPException(
            503, "Не удалось разобрать запрос. Укажите параметры вручную."
        ) from None


async def proposal(service: CalendarService, user: Principal, query: Search):
    connection, credential, selected = await service.planning_calendars(user)
    zone = timezone(query.zone)
    slots(query, [], datetime.now(UTC))
    start = datetime.combine(query.first, time(), zone) - timedelta(hours=1)
    end = datetime.combine(query.last + timedelta(days=1), time(), zone) + timedelta(hours=1)
    data = await service.events(user, start, end, selected_only=True)
    return {
        "options": slots(query, data.events, datetime.now(UTC), getattr(query, "start", None)),
        "calendars": {c.calendar_id: c.name for c in selected},
        "synced": connection.last_sync_at,
        "write": service.settings.calendar_write_enabled,
        "binding": binding(user, credential, selected),
    }


def binding(user, credential, selected):
    return hashlib.sha256(
        repr(
            (
                user.organization_id,
                user.user_id,
                credential.ciphertext,
                sorted((c.calendar_id, c.href, c.name) for c in selected),
            )
        ).encode()
    ).hexdigest()


def cipher(service):
    return Fernet(service.settings.credential_encryption_key.get_secret_value().encode())


async def process(request, session, user, body):
    service = calendar._service(request, session)
    try:
        explicit = set(body.model_fields_set)
        if not {"weekdays", "work_start", "work_end"} <= explicit:
            account = await session.get(Account, user.user_id)
            if account and account.organization_id == user.organization_id:
                prefs = account.preferences
                for field in ("weekdays", "work_start", "work_end", "start_minute", "end_minute"):
                    name = field.removeprefix("work_")
                    if (
                        field not in explicit
                        and name in prefs
                        and not (
                            field.endswith("_minute") and "work_" + field.split("_")[0] in explicit
                        )
                    ):
                        setattr(body, field, prefs[name])
        result = await proposal(service, user, body)
        scope = result.pop("binding")
        if isinstance(body, Choice):
            if body.calendar_id not in result["calendars"] or not result["options"]:
                raise HTTPException(409, "Время занято или календарь не выбран.")
            result["version"] = (
                cipher(service).encrypt((scope + body.model_dump_json()).encode()).decode()
            )
        return result
    except (CalendarIntegrationError, CredentialEncryptionError):
        raise HTTPException(409, "Подключите, выберите и синхронизируйте календари.") from None
    finally:
        if isinstance(service.client, YandexCalDAVClient):
            await service.client.aclose()


@planner_router.post("/planner/options")
async def options(body: Search, request: Request, user: User, session: DB):
    return await process(request, session, user, body)


@planner_router.post("/planner/preview")
async def preview(body: Choice, request: Request, user: User, session: DB):
    return await process(request, session, user, body)


@planner_router.post("/planner/confirm")
async def confirm(body: Confirmation, request: Request, user: User, session: DB):
    if not request.app.state.settings.calendar_write_enabled:
        raise HTTPException(403, "Запись в календарь отключена администратором.")
    service = calendar._service(request, session)

    async def write():
        raw = cipher(service).decrypt(body.version.encode(), ttl=600).decode()
        choice = Choice.model_validate_json(raw[64:])
        _, cred, selected = await service.planning_calendars(user)
        if raw[:64] != binding(user, cred, selected):
            raise HTTPException(409, "Изменилось подключение. Подтвердите новый вариант.")
        client = service.client
        if not isinstance(client, YandexCalDAVClient):
            raise HTTPException(403, "Запись доступна только через CalDAV.")
        username, password = service.cipher.decrypt_credentials(cred.ciphertext)
        target = next(c for c in selected if c.calendar_id == choice.calendar_id)
        start = choice.start.astimezone(UTC)
        end = start + timedelta(minutes=choice.duration)
        uid = hashlib.sha256(raw.encode()).hexdigest()

        async def verify():
            gap = timedelta(minutes=choice.buffer)
            batch = await client.fetch_events(username, password, selected, start - gap, end + gap)
            if not slots(choice, batch.events, datetime.now(UTC), start):
                raise HTTPException(409, "Время уже недоступно. Подберите новый вариант.")

        await client.create_once(username, password, target, uid, choice.title, start, end, verify)
        return {"uid": uid, "invitations_sent": False}

    try:
        return await run_owner_integration_lock(session, user, "yandex_calendar", write)
    except (InvalidToken, ValidationError, CalendarIntegrationError):
        raise HTTPException(409, "Срок подтверждения истёк или изменились календари.") from None
    except (CalendarError, CredentialEncryptionError):
        raise HTTPException(
            502,
            "Запись не подтверждена. Синхронизируйте календарь и проверьте событие перед повтором.",
        ) from None
    finally:
        if isinstance(service.client, YandexCalDAVClient):
            await service.client.aclose()

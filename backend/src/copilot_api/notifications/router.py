from datetime import UTC, datetime
from typing import Annotated
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.notifications.calendar_feed import CalendarFeed, default_calendar_feed
from copilot_api.notifications.categories import (
    CALENDAR_CATEGORIES,
    TIMEZONES,
    DeliveryStatus,
    NotificationCategory,
    timezone_label,
)
from copilot_api.notifications.outbox import Delivery, deliveries, enqueue, get_status
from copilot_api.notifications.settings_service import (
    MuteRequest,
    NotificationSettings,
    NotificationSettingsService,
    NotificationSettingsUpdate,
)
from copilot_api.notifications.worker import NotificationDispatcher
from copilot_api.schemas.auth import Principal
from copilot_api.services.dependencies import get_current_principal, get_db_session
from copilot_api.telegram.dependencies import get_telegram_settings_dependency, rate_limit
from copilot_api.telegram.linking import TelegramLinkService
from copilot_api.telegram.settings import TelegramSettings
from copilot_api.telegram.transport import MockTelegramTransport

router = APIRouter(prefix="/notifications", tags=["notifications"])
PrincipalDependency = Annotated[Principal, Depends(get_current_principal)]
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDependency = Annotated[TelegramSettings, Depends(get_telegram_settings_dependency)]


class TimezoneOption(BaseModel):
    model_config = ConfigDict(extra="forbid")
    id: str
    label: str


class CategoryAvailability(BaseModel):
    model_config = ConfigDict(extra="forbid")
    category: NotificationCategory
    available: bool
    reason: str | None


class Capabilities(BaseModel):
    model_config = ConfigDict(extra="forbid")
    timezones: list[TimezoneOption]
    categories: list[CategoryAvailability]
    test_delivery: bool


class TestDeliveryResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")
    notification_id: str
    status: DeliveryStatus


def get_calendar_feed(request: Request) -> CalendarFeed:
    """RC4 calendar reader; tests and demos may override it via app.state.calendar_feed."""
    feed = getattr(request.app.state, "calendar_feed", None)
    if feed is None:
        feed = default_calendar_feed()
        request.app.state.calendar_feed = feed
    return feed


CalendarFeedDependency = Annotated[CalendarFeed, Depends(get_calendar_feed)]


@router.get("/settings", response_model=NotificationSettings)
async def get_settings(
    principal: PrincipalDependency, session: SessionDependency
) -> NotificationSettings:
    return await NotificationSettingsService(session).get(
        principal.organization_id, principal.user_id
    )


@router.put("/settings", response_model=NotificationSettings)
async def put_settings(
    payload: NotificationSettingsUpdate,
    principal: PrincipalDependency,
    session: SessionDependency,
) -> NotificationSettings:
    return await NotificationSettingsService(session).save(
        principal.organization_id, principal.user_id, payload
    )


@router.post("/mute", response_model=NotificationSettings)
async def mute(
    payload: MuteRequest,
    principal: PrincipalDependency,
    session: SessionDependency,
) -> NotificationSettings:
    return await NotificationSettingsService(session).mute_for(
        principal.organization_id, principal.user_id, payload.duration_minutes
    )


@router.delete("/mute", response_model=NotificationSettings)
async def unmute(
    principal: PrincipalDependency, session: SessionDependency
) -> NotificationSettings:
    return await NotificationSettingsService(session).set_mute(
        principal.organization_id, principal.user_id, None
    )


@router.get("/capabilities", response_model=Capabilities)
async def capabilities(
    request: Request,
    principal: PrincipalDependency,
    session: SessionDependency,
    telegram: SettingsDependency,
    calendar: CalendarFeedDependency,
) -> Capabilities:
    now = datetime.now(UTC)
    snapshot = await calendar.snapshot(
        session, principal.organization_id, principal.user_id, now, now
    )
    calendar_reason = None if snapshot.available else snapshot.reason or "Календарь недоступен."
    from copilot_api.services.control import visible

    return Capabilities(
        timezones=[TimezoneOption(id=name, label=timezone_label(name)) for name in TIMEZONES],
        categories=[
            CategoryAvailability(
                category=category,
                available=category not in CALENDAR_CATEGORIES or calendar_reason is None,
                reason=calendar_reason if category in CALENDAR_CATEGORIES else None,
            )
            for category in NotificationCategory
            if category is not NotificationCategory.TEST
        ],
        test_delivery=telegram.enabled
        and await visible(session, request.app.state.settings, principal, "notifications"),
    )


@router.get("/deliveries", response_model=list[Delivery])
async def list_deliveries(
    principal: PrincipalDependency,
    session: SessionDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[Delivery]:
    return await deliveries(session, principal.organization_id, principal.user_id, limit)


@router.post("/test", response_model=TestDeliveryResponse, status_code=202)
async def send_test(
    request: Request,
    principal: PrincipalDependency,
    session: SessionDependency,
    telegram: SettingsDependency,
) -> TestDeliveryResponse:
    if not telegram.enabled:
        raise HTTPException(status_code=503, detail="Telegram integration is disabled.")
    link = await TelegramLinkService(session).active_link_for_owner(
        principal.organization_id, principal.user_id
    )
    if link is None:
        raise HTTPException(status_code=409, detail="Telegram is not linked.")
    rate_limit(
        request,
        "notification_test",
        3,
        f"{principal.organization_id}:{principal.user_id}",
        "Too many test notifications.",
    )
    notification_id = await enqueue(
        session,
        principal.organization_id,
        principal.user_id,
        NotificationCategory.TEST,
        f"test:{uuid4()}",
        {},
    )
    await session.commit()
    if notification_id is None:  # dedup key is random, so this cannot normally happen
        raise HTTPException(status_code=409, detail="Test notification already queued.")
    if telegram.transport == "mock" and request.app.state.settings.environment != "production":
        # Local demo: deliver right away through the mock transport (no worker process needed).
        dispatcher = NotificationDispatcher(
            request.app.state.session_factory,
            MockTelegramTransport(request.app.state.session_factory),
            telegram,
            calendar=get_calendar_feed(request),
        )
        await dispatcher.run_once(notification_id)
    status = await get_status(session, notification_id)
    return TestDeliveryResponse(
        notification_id=str(notification_id), status=status or DeliveryStatus.PENDING
    )

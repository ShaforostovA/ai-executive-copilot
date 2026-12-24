from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.calendar.models import (
    CalendarAuthenticationError,
    CalendarError,
    CalendarRateLimitError,
)
from copilot_api.infrastructure.calendar.yandex_caldav import YandexCalDAVClient
from copilot_api.infrastructure.credentials import CredentialCipher, CredentialEncryptionError
from copilot_api.infrastructure.database.repository import (
    AIRequestLimitError,
    PostgresDashboardRepository,
)
from copilot_api.infrastructure.gigachat.errors import GigaChatError
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.calendar import (
    CalendarEventsResponse,
    CalendarListResponse,
    CalendarSchedulerStatus,
    CalendarSelectionRequest,
    CalendarSyncResponse,
    YandexCalendarConnectRequest,
    YandexCalendarConnectResponse,
)
from copilot_api.services.calendar import CalendarIntegrationError, CalendarService
from copilot_api.services.dependencies import (
    get_current_principal,
    get_db_session,
    get_optional_analysis_provider,
)
from copilot_api.services.interfaces import AnalysisProvider
from copilot_api.services.workflow import AnalysisWorkflowError, AnalysisWorkflowService

integration_router = APIRouter(prefix="/integrations/calendar/yandex", tags=["calendar"])
calendar_router = APIRouter(prefix="/calendar", tags=["calendar"])


def _service(request: Request, session: AsyncSession) -> CalendarService:
    settings = request.app.state.settings
    return CalendarService(
        session,
        YandexCalDAVClient(
            str(settings.calendar_caldav_base_url),
            settings.calendar_timeout_seconds,
            settings.calendar_default_timezone,
        ),
        CredentialCipher(settings.credential_encryption_key),
        settings,
        getattr(request.app.state, "semantic_index_hooks", None),
    )


@integration_router.post("/connect", response_model=YandexCalendarConnectResponse)
async def connect_calendar(
    payload: YandexCalendarConnectRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> YandexCalendarConnectResponse:
    try:
        integration = await _service(request, session).connect(
            principal,
            payload.email,
            payload.password.get_secret_value(),
        )
    except (CalendarIntegrationError, CredentialEncryptionError):
        raise HTTPException(
            status_code=400,
            detail="Yandex Calendar configuration is invalid.",
        ) from None
    return YandexCalendarConnectResponse(integration=integration)


@integration_router.post("/verify", response_model=YandexCalendarConnectResponse)
async def verify_calendar(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> YandexCalendarConnectResponse:
    key = f"{principal.organization_id}:{principal.user_id}"
    if not request.app.state.calendar_verify_rate_limiter.allow(key):
        raise HTTPException(429, "Too many calendar verification attempts.")
    try:
        integration = await _service(request, session).verify(principal)
    except CalendarAuthenticationError:
        raise HTTPException(502, "Calendar authentication failed.") from None
    except (CalendarIntegrationError, CalendarError, CredentialEncryptionError):
        raise HTTPException(503, "Calendar verification failed.") from None
    return YandexCalendarConnectResponse(integration=integration)


@integration_router.get("/calendars", response_model=CalendarListResponse)
async def list_calendars(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CalendarListResponse:
    calendars = await _service(request, session).list_calendars(principal)
    return CalendarListResponse(calendars=calendars)


@integration_router.put("/selection", response_model=CalendarListResponse)
async def select_calendars(
    payload: CalendarSelectionRequest,
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CalendarListResponse:
    try:
        calendars = await _service(request, session).select_calendars(
            principal,
            payload.calendar_ids,
        )
    except CalendarIntegrationError as exc:
        status = 503 if "not connected" in str(exc) else 400
        raise HTTPException(status, str(exc)) from None
    return CalendarListResponse(calendars=calendars)


@integration_router.post("/sync", response_model=CalendarSyncResponse)
async def sync_calendar(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
    provider: Annotated[AnalysisProvider | None, Depends(get_optional_analysis_provider)],
) -> CalendarSyncResponse:
    settings = request.app.state.settings
    workflow = (
        AnalysisWorkflowService(
            PostgresDashboardRepository(session),
            provider,
            settings.gigachat_model,
            settings.gigachat_requests_per_minute,
            settings.gigachat_daily_request_limit,
        )
        if provider is not None
        else None
    )
    try:
        return await _service(request, session).sync(principal, workflow)
    except (AIRequestLimitError, CalendarRateLimitError):
        raise HTTPException(429, "Analysis request limit exceeded.") from None
    except (GigaChatError, AnalysisWorkflowError):
        raise HTTPException(
            503,
            "Analysis provider could not produce a validated result.",
        ) from None
    except CalendarAuthenticationError:
        raise HTTPException(502, "Calendar authentication failed.") from None
    except (CalendarIntegrationError, CalendarError, CredentialEncryptionError):
        raise HTTPException(503, "Calendar synchronization failed.") from None


@integration_router.delete("", status_code=204)
async def revoke_calendar(
    request: Request,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> Response:
    try:
        await _service(request, session).revoke(principal)
    except CredentialEncryptionError:
        raise HTTPException(503, "Credential storage is unavailable.") from None
    return Response(status_code=204)


@integration_router.get("/scheduler", response_model=CalendarSchedulerStatus)
async def scheduler_status(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_db_session)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> CalendarSchedulerStatus:
    settings = request.app.state.settings
    from copilot_api.services.control import visible

    allowed = await visible(session, settings, principal, "calendar_auto")
    return CalendarSchedulerStatus(
        enabled=allowed and settings.calendar_auto_sync_enabled,
        active=allowed and request.app.state.calendar_scheduler.active,
        interval_seconds=settings.calendar_auto_sync_interval_seconds,
        max_concurrent_syncs=settings.calendar_auto_sync_max_concurrent,
    )


@calendar_router.get("/events", response_model=CalendarEventsResponse)
async def calendar_events(
    request: Request,
    start: datetime,
    end: datetime,
    principal: Annotated[Principal, Depends(get_current_principal)],
    session: Annotated[AsyncSession, Depends(get_db_session)],
) -> CalendarEventsResponse:
    try:
        return await _service(request, session).events(principal, start, end)
    except CalendarIntegrationError:
        raise HTTPException(400, "Calendar range is invalid.") from None

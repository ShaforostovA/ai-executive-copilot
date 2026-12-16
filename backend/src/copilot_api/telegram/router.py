from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.schemas.auth import Principal
from copilot_api.services.dependencies import get_current_principal, get_db_session
from copilot_api.telegram.dependencies import (
    get_telegram_settings_dependency,
    rate_limit,
    require_mock_demo,
)
from copilot_api.telegram.linking import (
    NoPendingLinkError,
    TelegramLinkService,
    telegram_user_hint,
)
from copilot_api.telegram.messages import start_reply
from copilot_api.telegram.models import TelegramMockMessage
from copilot_api.telegram.schemas import (
    MockMessage,
    MockStartRequest,
    MockStartResponse,
    TelegramLinkStatus,
)
from copilot_api.telegram.schemas import TelegramLinkToken as TelegramLinkTokenResponse
from copilot_api.telegram.settings import TelegramSettings

router = APIRouter(prefix="/telegram", tags=["telegram"])
PrincipalDependency = Annotated[Principal, Depends(get_current_principal)]
SessionDependency = Annotated[AsyncSession, Depends(get_db_session)]
SettingsDependency = Annotated[TelegramSettings, Depends(get_telegram_settings_dependency)]


def link_service(session: AsyncSession, settings: TelegramSettings) -> TelegramLinkService:
    return TelegramLinkService(
        session,
        token_ttl=timedelta(seconds=settings.link_token_ttl_seconds),
        pending_ttl=timedelta(seconds=settings.pending_link_ttl_seconds),
    )


async def build_status(
    service: TelegramLinkService,
    principal: Principal,
    settings: TelegramSettings,
) -> TelegramLinkStatus:
    snapshot = await service.snapshot(principal.organization_id, principal.user_id)
    link = snapshot.pending or snapshot.active
    return TelegramLinkStatus(
        status="PENDING" if snapshot.pending else "ACTIVE" if snapshot.active else "NOT_LINKED",
        transport=settings.transport,
        bot_username=settings.bot_username,
        telegram_username=link.telegram_username if link else None,
        telegram_user_hint=telegram_user_hint(link.telegram_user_id) if link else None,
        requested_at=snapshot.pending.requested_at if snapshot.pending else None,
        pending_expires_at=snapshot.pending.pending_expires_at if snapshot.pending else None,
        linked_at=snapshot.active.linked_at if snapshot.active and not snapshot.pending else None,
    )


@router.get("/link", response_model=TelegramLinkStatus)
async def get_link(
    principal: PrincipalDependency,
    session: SessionDependency,
    settings: SettingsDependency,
) -> TelegramLinkStatus:
    return await build_status(link_service(session, settings), principal, settings)


@router.post("/link-token", response_model=TelegramLinkTokenResponse, status_code=201)
async def create_link_token(
    request: Request,
    principal: PrincipalDependency,
    session: SessionDependency,
    settings: SettingsDependency,
) -> TelegramLinkTokenResponse:
    if not settings.enabled:
        raise HTTPException(status_code=503, detail="Telegram integration is disabled.")
    rate_limit(
        request,
        "telegram_link_token",
        settings.link_token_rate_limit_per_minute,
        f"{principal.organization_id}:{principal.user_id}",
        "Too many Telegram link requests.",
    )
    issued = await link_service(session, settings).issue_token(
        principal.organization_id, principal.user_id
    )
    deep_link = (
        f"https://t.me/{settings.bot_username}?start={issued.token}"
        if settings.bot_username
        else None
    )
    return TelegramLinkTokenResponse(
        token=issued.token,
        deep_link=deep_link,
        command=f"/start {issued.token}",
        expires_at=issued.expires_at,
    )


@router.post("/link/confirm", response_model=TelegramLinkStatus)
async def confirm_link(
    principal: PrincipalDependency,
    session: SessionDependency,
    settings: SettingsDependency,
) -> TelegramLinkStatus:
    service = link_service(session, settings)
    try:
        await service.confirm(principal.organization_id, principal.user_id)
    except NoPendingLinkError:
        raise HTTPException(
            status_code=409, detail="No pending Telegram link to confirm."
        ) from None
    return await build_status(service, principal, settings)


@router.post("/link/reject", response_model=TelegramLinkStatus)
async def reject_link(
    principal: PrincipalDependency,
    session: SessionDependency,
    settings: SettingsDependency,
) -> TelegramLinkStatus:
    service = link_service(session, settings)
    await service.reject(principal.organization_id, principal.user_id)
    return await build_status(service, principal, settings)


@router.delete("/link", status_code=204)
async def unlink(
    principal: PrincipalDependency,
    session: SessionDependency,
    settings: SettingsDependency,
) -> Response:
    await link_service(session, settings).unlink(principal.organization_id, principal.user_id)
    return Response(status_code=204)


@router.post("/mock/start", response_model=MockStartResponse)
async def mock_start(
    payload: MockStartRequest,
    request: Request,
    principal: PrincipalDependency,
    session: SessionDependency,
    settings: SettingsDependency,
) -> MockStartResponse:
    """Local demo only: simulates `/start <token>` sent by a synthetic Telegram user."""
    require_mock_demo(request, settings)
    rate_limit(
        request,
        "telegram_mock_start",
        settings.start_attempts_per_window,
        f"{principal.organization_id}:{principal.user_id}",
        "Too many Telegram start attempts.",
    )
    outcome = await link_service(session, settings).consume_start(
        payload.token,
        telegram_user_id=payload.telegram_user_id,
        chat_id=payload.telegram_user_id,
        chat_type="private",
        username=payload.username,
    )
    return MockStartResponse(reply=start_reply(outcome))


@router.get("/mock/messages", response_model=list[MockMessage])
async def mock_messages(
    request: Request,
    principal: PrincipalDependency,
    session: SessionDependency,
    settings: SettingsDependency,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> list[MockMessage]:
    """Local demo only: messages the mock transport 'sent' to the owner's linked chat."""
    require_mock_demo(request, settings)
    link = await link_service(session, settings).active_link_for_owner(
        principal.organization_id, principal.user_id
    )
    if link is None:
        return []
    rows = (
        (
            await session.execute(
                select(TelegramMockMessage)
                .where(
                    TelegramMockMessage.chat_id == link.chat_id,
                    TelegramMockMessage.created_at >= link.requested_at,
                )
                .order_by(TelegramMockMessage.id.desc())
                .limit(limit)
            )
        )
        .scalars()
        .all()
    )
    return [MockMessage(message_id=row.id, text=row.text, sent_at=row.created_at) for row in rows]

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import AnalysisResult, SourceMessage
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.dashboard import (
    Digest,
    IntegrationStatus,
    ServiceStatus,
    SourceDetail,
    SourcePreferences,
)
from copilot_api.schemas.errors import ErrorResponse
from copilot_api.services.dashboard import DashboardService
from copilot_api.services.dependencies import (
    get_current_principal,
    get_dashboard_service,
    get_db_session,
)
from copilot_api.transcription.router import get_settings as speech_settings

router = APIRouter(tags=["dashboard"])
DashboardServiceDependency = Annotated[DashboardService, Depends(get_dashboard_service)]
PrincipalDependency = Annotated[Principal, Depends(get_current_principal)]


@router.get("/dashboard", response_model=Digest)
async def get_dashboard(
    service: DashboardServiceDependency,
    principal: PrincipalDependency,
) -> Digest:
    return await service.get_dashboard(principal.organization_id, principal.user_id)


@router.get("/integrations", response_model=list[IntegrationStatus])
async def list_integrations(
    service: DashboardServiceDependency,
    principal: PrincipalDependency,
) -> list[IntegrationStatus]:
    return await service.list_integrations(principal.organization_id, principal.user_id)


@router.get(
    "/sources/{source_id}",
    response_model=SourceDetail,
    responses={404: {"model": ErrorResponse}},
)
async def get_source(
    source_id: UUID,
    service: DashboardServiceDependency,
    principal: PrincipalDependency,
) -> SourceDetail:
    source = await service.get_source(
        source_id,
        principal.organization_id,
        principal.user_id,
    )
    if source is None:
        raise HTTPException(status_code=404, detail="Source not found.")
    return source


Session = Annotated[AsyncSession, Depends(get_db_session)]


@router.get("/system/services")
async def system_services(
    request: Request, principal: PrincipalDependency, session: Session
) -> list[ServiceStatus]:
    settings = request.app.state.settings
    speech = speech_settings(request)
    last = None
    enabled = settings.gigachat_enabled and bool(settings.gigachat_credentials)
    if enabled and not settings.use_demo_repository:
        last = await session.scalar(
            select(func.max(AnalysisResult.created_at))
            .join(SourceMessage, SourceMessage.id == AnalysisResult.source_message_id)
            .where(
                AnalysisResult.owner_id == principal.user_id,
                AnalysisResult.organization_id == principal.organization_id,
                SourceMessage.data_origin == "LIVE",
                AnalysisResult.data_origin == "LIVE",
            )
        )
    return [
        ServiceStatus(
            name="GigaChat",
            mode="configured" if enabled else "disabled",
            setup="GIGACHAT_ENABLED, GIGACHAT_CREDENTIALS",
            last_success=last,
        ),
        ServiceStatus(
            name="Qdrant",
            mode="mock"
            if settings.semantic_use_mock_providers
            else ("configured" if settings.semantic_enabled else "disabled"),
            setup="FULL, GIGACHAT_EMBEDDING_DIMENSION",
        ),
        ServiceStatus(
            name="AI-ассистент",
            mode="mock"
            if settings.assistant_use_mock_provider
            else ("configured" if settings.assistant_enabled else "disabled"),
            setup="FULL, GIGACHAT_ENABLED",
        ),
        ServiceStatus(
            name="Распознавание аудио", mode=speech.provider, setup="FULL, WHISPER_MODEL_DIR"
        ),
    ]


@router.put("/dashboard/sources/{source_id}", status_code=204)
async def preferences(
    source_id: UUID, body: SourcePreferences, session: Session, principal: PrincipalDependency
) -> None:
    result = await session.scalar(
        update(SourceMessage)
        .where(
            SourceMessage.id == source_id,
            SourceMessage.owner_id == principal.user_id,
            SourceMessage.organization_id == principal.organization_id,
        )
        .values(**body.model_dump())
        .returning(SourceMessage.id)
    )
    if result is None:
        raise HTTPException(404, "Source not found.")
    await session.commit()

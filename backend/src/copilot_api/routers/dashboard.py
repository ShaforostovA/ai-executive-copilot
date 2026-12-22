from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import AnalysisResult, SourceMessage
from copilot_api.infrastructure.gigachat.live_acceptance import LiveCompletionLimiter
from copilot_api.infrastructure.semantic.models import SemanticIndexJobRecord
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
from copilot_api.transcription.models import MeetingRecording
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
    indexed = spoken = None
    index_problem = speech_problem = None
    if not settings.use_demo_repository:
        if settings.semantic_enabled and not settings.semantic_use_mock_providers:
            jobs = SemanticIndexJobRecord
            condition = (
                jobs.organization_id == principal.organization_id,
                jobs.owner_id == principal.user_id,
                jobs.operation == "UPSERT",
            )
            indexed = await session.scalar(
                select(func.max(jobs.updated_at)).where(*condition, jobs.status == "SUCCEEDED")
            )
            failed = await session.scalar(
                select(func.max(jobs.updated_at)).where(
                    *condition, jobs.status.in_(("FAILED", "RETRY"))
                )
            )
            if failed and (not indexed or failed > indexed):
                index_problem = "Есть ошибки индексации. Проверьте Qdrant и лимит эмбеддингов."
        if speech.provider == "faster_whisper":
            recordings = MeetingRecording
            condition = (
                recordings.organization_id == principal.organization_id,
                recordings.owner_id == principal.user_id,
                recordings.provider == "faster_whisper",
            )
            spoken = await session.scalar(
                select(func.max(recordings.ready_at)).where(
                    *condition, recordings.transcript_provider == "faster_whisper"
                )
            )
            failed = await session.scalar(
                select(func.max(recordings.updated_at)).where(
                    *condition, recordings.error_code.is_not(None)
                )
            )
            if failed and (not spoken or failed > spoken):
                speech_problem = (
                    "Есть ошибки обработки. Проверьте очередь, модель, память и общий том."
                )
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
    problem = None
    if enabled and settings.pilot_budget_dir is not None:
        directory = settings.pilot_budget_dir

        def warning(key: str, limit: int) -> str | None:
            reason = LiveCompletionLimiter(directory / f"{key}.json", limit).problem()
            return f"{key}: {reason}" if reason else None

        oauth = warning("oauth", settings.pilot_oauth)
        problem = warning("completions", settings.pilot_completions) or oauth
        if settings.semantic_enabled:
            index_problem = (
                index_problem or warning("embeddings", settings.pilot_embeddings) or oauth
            )
    return [
        ServiceStatus(
            name="GigaChat",
            mode="configured" if enabled else "disabled",
            setup="GIGACHAT_ENABLED, GIGACHAT_CREDENTIALS",
            last_success=last,
            problem=problem,
        ),
        ServiceStatus(
            name="Qdrant",
            last_success=indexed,
            problem=index_problem,
            mode="mock"
            if settings.semantic_use_mock_providers
            else ("configured" if settings.semantic_enabled else "disabled"),
            setup="FULL, GIGACHAT_EMBEDDING_DIMENSION",
        ),
        ServiceStatus(
            name="AI-ассистент",
            problem=(problem or index_problem) if settings.assistant_enabled else None,
            mode="mock"
            if settings.assistant_use_mock_provider
            else ("configured" if settings.assistant_enabled else "disabled"),
            setup="FULL, GIGACHAT_ENABLED",
        ),
        ServiceStatus(
            name="Распознавание аудио",
            last_success=spoken,
            problem=speech_problem,
            mode=speech.provider,
            setup="LOCAL_SPEECH или FULL, WHISPER_MODEL_DIR",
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

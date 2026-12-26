from collections.abc import AsyncIterator

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.core.config import Settings
from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
from copilot_api.infrastructure.demo_repository import DemoDashboardRepository
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.infrastructure.semantic.composite import CompositeSemanticSourceRepository
from copilot_api.infrastructure.semantic.local import DemoSemanticSourceRepository
from copilot_api.infrastructure.semantic.meetings import PostgresMeetingSemanticSourceRepository
from copilot_api.infrastructure.semantic.orchestration import SemanticIndexingService
from copilot_api.infrastructure.semantic.postgres import PostgresSemanticSourceRepository
from copilot_api.infrastructure.semantic.rag import AssistantContextBuilder
from copilot_api.infrastructure.semantic.search import SemanticSearchService
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.infrastructure.semantic.sources import SemanticSourceRepository
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.common import DataOrigin
from copilot_api.services.assistant import (
    AssistantService,
    PostgresAssistantCompletionBudget,
)
from copilot_api.services.auth import AuthService
from copilot_api.services.dashboard import DashboardService
from copilot_api.services.interfaces import AnalysisProvider


def get_app_settings(request: Request) -> Settings:
    return request.app.state.settings


async def get_db_session(request: Request) -> AsyncIterator[AsyncSession]:
    from contextlib import AsyncExitStack

    async with AsyncExitStack() as stack, request.app.state.session_factory() as session:
        request.state.policy_stack = stack
        try:
            yield session
        except HTTPException as error:
            await audit_result(request, session, error.status_code)
            raise
        else:
            await audit_result(request, session, 200)


async def audit_result(request, session, status):
    from copilot_api.infrastructure.database.models import ControlEvent

    audit = getattr(request.state, "audit", None)
    if not audit or (status < 400 and not audit[2]):
        return
    principal, operation, _ = audit
    await session.rollback()
    session.add(
        ControlEvent(
            organization_id=principal.organization_id,
            actor=principal.user_id,
            action=f"result.{operation}.{status}",
        )
    )
    await session.commit()


def get_auth_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> AuthService:
    settings = request.app.state.settings
    return AuthService(session, settings.session_ttl_minutes)


async def get_current_principal(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> Principal:
    settings = request.app.state.settings
    token = request.cookies.get(settings.session_cookie_name)
    if token is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    principal = await AuthService(
        session,
        settings.session_ttl_minutes,
    ).get_principal(token)
    if principal is None:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if settings.deployment_profile != "legacy":
        from copilot_api.services.control import permit, required

        path = request.scope["route"].path.removeprefix(settings.api_v1_prefix)
        key = required(path, request.method)
        if request.method != "GET" and path.startswith(("/integrations/", "/telegram/")):
            module = (
                "telegram"
                if path.startswith("/telegram/")
                else "calendar"
                if "/calendar/" in path
                else "mail"
            )
            op = "disconnect" if request.method == "DELETE" else path.rsplit("/", 1)[-1]
            if op in {
                "connect",
                "verify",
                "selection",
                "sync",
                "disconnect",
                "confirm",
                "reject",
                "link-token",
            }:
                request.state.audit = (principal, f"{op}.{module}", True)
        if key:
            request.state.permissions = await request.state.policy_stack.enter_async_context(
                permit(request.app.state.session_factory, settings, principal.user_id, key)
            )
            if key == "speech" and path.endswith(("/content", "/retry", "/retranscribe")):
                from sqlalchemy import text

                queued = await session.scalar(
                    text(
                        "select count(*) from transcription_jobs where status in ('QUEUED','LEASED','RETRY')"
                    )
                )
                if queued >= (5 if settings.deployment_profile == "lite" else 32):
                    raise HTTPException(429, "Очередь распознавания заполнена. Повторите позже.")
    return principal


def get_dashboard_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> DashboardService:
    if request.app.state.settings.use_demo_repository:
        repository = DemoDashboardRepository()
    else:
        repository = PostgresDashboardRepository(session)
    return DashboardService(repository)


async def get_analysis_provider(request: Request) -> AsyncIterator[AnalysisProvider]:
    permissions = getattr(request.state, "permissions", None)
    if permissions is not None and "mail_ai" not in permissions:
        yield None
        return
    if not request.app.state.settings.gigachat_enabled:
        raise HTTPException(status_code=503, detail="LIVE AI is disabled.")
    async with GigaChatProvider(request.app.state.settings) as provider:
        yield provider


async def get_optional_analysis_provider(
    request: Request,
) -> AsyncIterator[AnalysisProvider | None]:
    allowed = getattr(request.state, "permissions", None)
    task = "calendar_ai" if "/calendar/" in request.url.path else "mail_ai"
    if not request.app.state.settings.gigachat_enabled or (
        allowed is not None and task not in allowed
    ):
        yield None
        return
    async with GigaChatProvider(request.app.state.settings) as provider:
        yield provider


def _semantic_memory(request: Request) -> SemanticMemoryService:
    embeddings = request.app.state.semantic_embeddings
    store = request.app.state.semantic_store
    if embeddings is None or store is None:
        raise HTTPException(status_code=503, detail="Semantic search is disabled.")
    return SemanticMemoryService(embeddings, store)


def _semantic_sources(request: Request, session: AsyncSession) -> SemanticSourceRepository:
    settings = request.app.state.settings
    if settings.use_demo_repository:
        return DemoSemanticSourceRepository(DemoDashboardRepository())
    return CompositeSemanticSourceRepository(
        [
            PostgresSemanticSourceRepository(
                session,
                settings.semantic_max_segment_chars,
                settings.semantic_overlap_chars,
            ),
            PostgresMeetingSemanticSourceRepository(session),
        ]
    )


def _semantic_origin(request: Request) -> DataOrigin | None:
    if request.app.state.settings.semantic_use_mock_providers:
        return DataOrigin.DEMO
    return None


def get_semantic_indexing_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> SemanticIndexingService:
    return SemanticIndexingService(
        _semantic_sources(request, session),
        _semantic_memory(request),
        request.app.state.semantic_index_locks,
        _semantic_origin(request),
    )


def build_semantic_search_service(
    request: Request,
    session: AsyncSession,
) -> SemanticSearchService:
    return SemanticSearchService(
        _semantic_sources(request, session),
        _semantic_memory(request),
        _semantic_origin(request),
        request.app.state.settings.semantic_min_score,
        request.app.state.settings.semantic_use_mock_providers,
    )


def get_semantic_search_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> SemanticSearchService:
    return build_semantic_search_service(request, session)


def get_assistant_service(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> AssistantService:
    settings = request.app.state.settings
    provider = request.app.state.assistant_provider
    conversations = request.app.state.assistant_conversations
    if provider is None or conversations is None:
        raise HTTPException(status_code=503, detail="AI assistant is disabled.")
    if settings.use_demo_repository:
        budget = request.app.state.assistant_memory_budget
    else:
        budget = PostgresAssistantCompletionBudget(
            PostgresDashboardRepository(session),
            settings.gigachat_requests_per_minute,
            settings.gigachat_daily_request_limit,
        )
    return AssistantService(
        build_semantic_search_service(request, session),
        provider,
        conversations,
        budget,
        AssistantContextBuilder(
            settings.assistant_max_context_chars,
            settings.assistant_max_history_chars,
            settings.assistant_max_document_chars,
        ),
        DataOrigin.DEMO if settings.assistant_use_mock_provider else DataOrigin.LIVE,
        not settings.use_demo_repository,
    )

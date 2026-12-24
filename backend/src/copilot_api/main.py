import asyncio
import os
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from uuid import uuid4

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy.exc import SQLAlchemyError
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from copilot_api.core.config import Settings, get_settings
from copilot_api.core.errors import register_exception_handlers
from copilot_api.core.middleware import RequestIDMiddleware
from copilot_api.core.request_guards import OriginCSRFMiddleware, SlidingWindowRateLimiter
from copilot_api.infrastructure.database.engine import (
    create_database_engine,
    create_session_factory,
)
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.infrastructure.gigachat.rag import GigaChatRAGProvider
from copilot_api.infrastructure.semantic.conversations import InMemoryConversationRepository
from copilot_api.infrastructure.semantic.gigachat import GigaChatEmbeddingProvider
from copilot_api.infrastructure.semantic.hooks import SemanticIndexHooks
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.postgres_conversations import (
    PostgresConversationRepository,
)
from copilot_api.infrastructure.semantic.postgres_indexing_jobs import PostgresIndexingJobRepository
from copilot_api.infrastructure.semantic.processor import SemanticIndexingJobProcessor
from copilot_api.infrastructure.semantic.qdrant import QdrantVectorStore
from copilot_api.infrastructure.semantic.rag import MockAssistantProvider
from copilot_api.infrastructure.semantic.reconciliation import SemanticStartupReconciler
from copilot_api.infrastructure.semantic.sentence_transformers import (
    SentenceTransformerEmbeddingWorker,
)
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.routers import api_v1_router
from copilot_api.routers.health import router as health_router
from copilot_api.services.assistant import InMemoryAssistantCompletionBudget
from copilot_api.services.calendar_scheduler import CalendarSyncScheduler
from copilot_api.services.indexing_worker import IndexingWorker
from copilot_api.services.maintenance import cleanup_expired_sessions
from copilot_api.services.yandex_scheduler import YandexSyncScheduler


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    engine = create_database_engine(settings)
    session_factory = create_session_factory(engine)
    semantic_embeddings = None
    semantic_store = None
    if settings.semantic_enabled:
        if settings.semantic_use_mock_providers:
            semantic_embeddings = MockEmbeddingProvider()
            semantic_store = InMemoryVectorStore()
        else:
            if settings.semantic_embedding_provider == "e5_small":
                semantic_embeddings = SentenceTransformerEmbeddingWorker(settings)
            else:
                if settings.gigachat_embedding_dimension is None:
                    raise ValueError(
                        "COPILOT_GIGACHAT_EMBEDDING_DIMENSION is required for semantic search."
                    )
                semantic_embeddings = GigaChatEmbeddingProvider(settings)
            semantic_store = QdrantVectorStore.from_settings(
                settings,
                semantic_embeddings.dimension,
                model_fingerprint=semantic_embeddings.model_info.fingerprint,
            )
    assistant_provider = None
    assistant_conversations = None
    assistant_memory_budget = None
    if settings.assistant_enabled:
        assistant_provider = (
            MockAssistantProvider()
            if settings.assistant_use_mock_provider
            else GigaChatRAGProvider(settings)
        )
        assistant_conversations = (
            InMemoryConversationRepository(
                max_conversations=settings.assistant_max_conversations,
                max_messages_per_conversation=settings.assistant_max_messages_per_conversation,
                ttl_seconds=settings.assistant_conversation_ttl_seconds,
            )
            if settings.use_demo_repository
            else PostgresConversationRepository(session_factory, settings)
        )
        assistant_memory_budget = InMemoryAssistantCompletionBudget(
            settings.gigachat_daily_request_limit
        )
    semantic_index_worker = None
    semantic_index_session = None
    semantic_index_worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid4()}"
    semantic_index_hooks = None
    if settings.semantic_index_worker_enabled:
        semantic_index_session = session_factory()
        semantic_index_worker = IndexingWorker(
            PostgresIndexingJobRepository(
                semantic_index_session, manage_transactions=True, policy_settings=settings
            ),
            SemanticIndexingJobProcessor(
                session_factory,
                SemanticMemoryService(semantic_embeddings, semantic_store),
                settings.semantic_max_segment_chars,
                settings.semantic_overlap_chars,
                settings=settings,
            ),
        )
    if settings.semantic_enabled:
        semantic_index_hooks = SemanticIndexHooks()
    yandex_scheduler = YandexSyncScheduler(
        session_factory, settings, semantic_hooks=semantic_index_hooks
    )
    calendar_scheduler = CalendarSyncScheduler(
        session_factory,
        settings,
        semantic_hooks=semantic_index_hooks,
        analysis_provider_factory=(
            (lambda: GigaChatProvider(settings)) if settings.gigachat_enabled else None
        ),
    )

    async def maintenance_loop() -> None:
        while True:
            try:
                await cleanup_expired_sessions(session_factory)
            except (SQLAlchemyError, OSError, TimeoutError):
                pass
            await asyncio.sleep(settings.session_cleanup_interval_seconds)

    async def semantic_indexing_loop() -> None:
        while True:
            try:
                outcome = await semantic_index_worker.run_once(semantic_index_worker_id)
                if outcome is None:
                    await asyncio.sleep(1.0)
            except (SQLAlchemyError, OSError, TimeoutError):
                if semantic_index_session is not None:
                    with suppress(SQLAlchemyError):
                        await semantic_index_session.rollback()
                await asyncio.sleep(1.0)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        maintenance_task = (
            asyncio.create_task(maintenance_loop()) if not settings.use_demo_repository else None
        )
        auto_sync_task = (
            asyncio.create_task(yandex_scheduler.run()) if yandex_scheduler.active else None
        )
        calendar_sync_task = (
            asyncio.create_task(calendar_scheduler.run()) if calendar_scheduler.active else None
        )
        semantic_indexing_task = (
            asyncio.create_task(semantic_indexing_loop())
            if semantic_index_worker is not None
            else None
        )
        app.state.managed_tasks = {
            "maintenance": maintenance_task,
            "mail": auto_sync_task,
            "calendar": calendar_sync_task,
            "index": semantic_indexing_task,
        }
        start_embeddings = getattr(semantic_embeddings, "start", None)
        if start_embeddings is not None and settings.deployment_profile == "legacy":
            await start_embeddings()
        if settings.semantic_reconcile_on_startup and settings.deployment_profile == "legacy":
            await SemanticStartupReconciler(
                session_factory,
                SemanticMemoryService(semantic_embeddings, semantic_store),
                max_segment_chars=settings.semantic_max_segment_chars,
                overlap_chars=settings.semantic_overlap_chars,
            ).reconcile()
        try:
            yield
        finally:
            tasks = [
                task
                for task in (
                    maintenance_task,
                    auto_sync_task,
                    calendar_sync_task,
                    semantic_indexing_task,
                )
                if task is not None
            ]
            for task in tasks:
                task.cancel()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            for resource in (semantic_embeddings, semantic_store, assistant_provider):
                close = getattr(resource, "aclose", None)
                if close is not None:
                    await close()
            if semantic_index_session is not None:
                await semantic_index_session.close()
            await engine.dispose()

    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.session_factory = session_factory
    app.state.semantic_embeddings = semantic_embeddings
    app.state.semantic_store = semantic_store
    app.state.semantic_index_locks = {}
    app.state.semantic_index_hooks = semantic_index_hooks
    app.state.assistant_provider = assistant_provider
    app.state.assistant_conversations = assistant_conversations
    app.state.assistant_memory_budget = assistant_memory_budget
    app.state.yandex_scheduler = yandex_scheduler
    app.state.calendar_scheduler = calendar_scheduler
    app.state.login_rate_limiter = SlidingWindowRateLimiter(
        settings.login_rate_limit_attempts,
        60.0,
    )
    app.state.yandex_verify_rate_limiter = SlidingWindowRateLimiter(
        settings.yandex_verify_rate_limit_attempts,
        60.0,
    )
    app.state.calendar_verify_rate_limiter = SlidingWindowRateLimiter(
        settings.calendar_verify_rate_limit_attempts,
        60.0,
    )
    origins = sorted(settings.allowed_origin_set)
    app.add_middleware(OriginCSRFMiddleware, allowed_origins=set(origins))
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Content-Type", "X-Request-ID"],
    )
    app.add_middleware(RequestIDMiddleware)
    app.add_middleware(
        ProxyHeadersMiddleware,
        trusted_hosts=[ip.strip() for ip in settings.trusted_proxy_ips.split(",") if ip.strip()],
    )
    register_exception_handlers(app)
    app.include_router(health_router)
    app.include_router(api_v1_router, prefix=settings.api_v1_prefix)
    return app


app = create_app()

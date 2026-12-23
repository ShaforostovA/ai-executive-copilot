from uuid import UUID

from sqlalchemy.ext.asyncio import async_sessionmaker

from copilot_api.infrastructure.gigachat.errors import (
    GigaChatNetworkError,
    GigaChatRateLimitError,
    GigaChatServiceUnavailableError,
    GigaChatTimeoutError,
)
from copilot_api.infrastructure.semantic.indexing_jobs import IndexingJob
from copilot_api.infrastructure.semantic.meetings import PostgresMeetingSemanticSourceRepository
from copilot_api.infrastructure.semantic.postgres import PostgresSemanticSourceRepository
from copilot_api.infrastructure.semantic.qdrant import VectorStoreTemporaryError
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.services.indexing_worker import IndexingTemporaryError

_TEMPORARY_ERRORS = (
    VectorStoreTemporaryError,
    GigaChatNetworkError,
    GigaChatRateLimitError,
    GigaChatServiceUnavailableError,
    GigaChatTimeoutError,
)


class SemanticIndexingJobProcessor:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        memory: SemanticMemoryService,
        max_segment_chars: int = 1200,
        overlap_chars: int = 200,
        settings=None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self.memory = memory
        self.max_segment_chars = max_segment_chars
        self.overlap_chars = overlap_chars

    async def upsert(self, job: IndexingJob) -> None:
        try:
            from fastapi import HTTPException

            from copilot_api.services.control import permit

            if self.settings is None:
                await self._upsert(job)
            else:
                async with permit(self.session_factory, self.settings, job.owner_id, "memory"):
                    await self._upsert(job)
        except HTTPException as exc:
            raise IndexingTemporaryError("Indexing paused") from exc
        except _TEMPORARY_ERRORS as exc:
            raise IndexingTemporaryError("Temporary semantic provider failure") from exc

    async def _upsert(self, job: IndexingJob) -> None:
        async with self.session_factory() as session:
            sources = (
                PostgresSemanticSourceRepository(
                    session, self.max_segment_chars, self.overlap_chars
                )
                if job.source_type == "source_message"
                else PostgresMeetingSemanticSourceRepository(session)
            )
            snapshots = await sources.get_sources(
                job.organization_id,
                job.owner_id,
                {UUID(job.source_id)},
            )
            await self.memory.store.delete(
                job.organization_id,
                job.owner_id,
                {job.source_id},
            )
            if not snapshots:
                return
            documents = [document for snapshot in snapshots for document in snapshot.documents]
            await self.memory.index(documents)

    async def delete(self, job: IndexingJob) -> None:
        try:
            await self.memory.store.delete(
                job.organization_id,
                job.owner_id,
                {job.source_id},
            )
        except _TEMPORARY_ERRORS as exc:
            raise IndexingTemporaryError("Temporary semantic provider failure") from exc

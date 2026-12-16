from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.infrastructure.database.models import User
from copilot_api.infrastructure.semantic.composite import CompositeSemanticSourceRepository
from copilot_api.infrastructure.semantic.meetings import PostgresMeetingSemanticSourceRepository
from copilot_api.infrastructure.semantic.orchestration import SemanticIndexingService
from copilot_api.infrastructure.semantic.postgres import PostgresSemanticSourceRepository
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.schemas.common import DataOrigin


@dataclass(frozen=True)
class ReconciliationSummary:
    owners: int
    source_documents: int
    indexed_documents: int
    deleted_vectors: int


class SemanticStartupReconciler:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        memory: SemanticMemoryService,
        *,
        max_segment_chars: int = 1200,
        overlap_chars: int = 200,
        batch_size: int = 100,
    ) -> None:
        self.session_factory = session_factory
        self.memory = memory
        self.max_segment_chars = max_segment_chars
        self.overlap_chars = overlap_chars
        self.batch_size = batch_size

    async def reconcile(self) -> ReconciliationSummary:
        async with self.session_factory() as session:
            owners = set((await session.execute(select(User.organization_id, User.id))).all())
        totals = ReconciliationSummary(0, 0, 0, 0)
        for organization_id, owner_id in sorted(owners, key=lambda item: (str(item[0]), item[1])):
            totals = await self._reconcile_owner(organization_id, owner_id, totals)
        return totals

    async def _reconcile_owner(
        self,
        organization_id: UUID,
        owner_id: UUID,
        totals: ReconciliationSummary,
    ) -> ReconciliationSummary:
        async with self.session_factory() as session:
            sources = CompositeSemanticSourceRepository(
                [
                    PostgresSemanticSourceRepository(
                        session, self.max_segment_chars, self.overlap_chars
                    ),
                    PostgresMeetingSemanticSourceRepository(session),
                ]
            )
            result = await SemanticIndexingService(
                sources,
                self.memory,
                {},
                DataOrigin.DEMO,
                self.batch_size,
            ).index(organization_id, owner_id)
        return ReconciliationSummary(
            owners=totals.owners + 1,
            source_documents=totals.source_documents + result.source_documents,
            indexed_documents=totals.indexed_documents + result.indexed_documents,
            deleted_vectors=totals.deleted_vectors + result.deleted_vectors,
        )

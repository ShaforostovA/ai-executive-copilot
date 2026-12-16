from uuid import UUID

from copilot_api.infrastructure.semantic.sources import (
    INDEXABLE_SOURCE_TYPES,
    SemanticSourceSnapshot,
    map_source_to_documents,
)
from copilot_api.schemas.dashboard import SourceDetail
from copilot_api.services.interfaces import DashboardRepository


class InMemorySemanticSourceRepository:
    def __init__(self, sources: list[SourceDetail] | None = None) -> None:
        self.sources = list(sources or [])

    async def list_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> list[SemanticSourceSnapshot]:
        return self._filter(organization_id, owner_id, None)

    async def get_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID],
    ) -> list[SemanticSourceSnapshot]:
        return self._filter(organization_id, owner_id, source_ids)

    def _filter(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID] | None,
    ) -> list[SemanticSourceSnapshot]:
        return [
            _snapshot(source)
            for source in sorted(
                self.sources,
                key=lambda item: (item.source_timestamp, item.source_id),
            )
            if source.tenant_id == organization_id
            and source.owner_id == owner_id
            and source.source_type in INDEXABLE_SOURCE_TYPES
            and (source_ids is None or source.source_id in source_ids)
        ]


class DemoSemanticSourceRepository:
    def __init__(self, dashboard: DashboardRepository) -> None:
        self.dashboard = dashboard

    async def list_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> list[SemanticSourceSnapshot]:
        digest = await self.dashboard.get_current_digest(organization_id, owner_id)
        return await self.get_sources(
            organization_id,
            owner_id,
            {item.source_id for item in digest.attention_items},
        )

    async def get_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID],
    ) -> list[SemanticSourceSnapshot]:
        snapshots = []
        for source_id in sorted(source_ids):
            source = await self.dashboard.get_source_by_id(
                source_id,
                organization_id,
                owner_id,
            )
            if source is not None and source.source_type in INDEXABLE_SOURCE_TYPES:
                snapshots.append(_snapshot(source))
        return snapshots


def _snapshot(source: SourceDetail) -> SemanticSourceSnapshot:
    return SemanticSourceSnapshot(
        source=source,
        created_at=source.source_timestamp,
        updated_at=source.source_timestamp,
        documents=map_source_to_documents(
            source,
            created_at=source.source_timestamp,
            updated_at=source.source_timestamp,
        ),
    )

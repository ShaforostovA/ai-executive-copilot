from uuid import UUID

from copilot_api.infrastructure.semantic.sources import (
    SemanticSourceRepository,
    SemanticSourceSnapshot,
)


class CompositeSemanticSourceRepository:
    def __init__(self, repositories: list[SemanticSourceRepository]) -> None:
        self.repositories = repositories

    async def list_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> list[SemanticSourceSnapshot]:
        snapshots = []
        for repository in self.repositories:
            snapshots.extend(await repository.list_sources(organization_id, owner_id))
        return snapshots

    async def get_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID],
    ) -> list[SemanticSourceSnapshot]:
        snapshots = []
        for repository in self.repositories:
            snapshots.extend(await repository.get_sources(organization_id, owner_id, source_ids))
        return snapshots

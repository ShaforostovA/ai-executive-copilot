import asyncio
from typing import Literal
from uuid import UUID

from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.infrastructure.semantic.sources import SemanticSourceRepository
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.semantic import SemanticIndexResponse


class SemanticIndexingService:
    def __init__(
        self,
        sources: SemanticSourceRepository,
        memory: SemanticMemoryService,
        locks: dict[tuple[UUID, UUID], asyncio.Lock],
        data_origin: DataOrigin | None = None,
        batch_size: int = 100,
    ) -> None:
        self.sources = sources
        self.memory = memory
        self.locks = locks
        self.data_origin = data_origin
        self.batch_size = batch_size

    async def index(
        self,
        organization_id: UUID,
        owner_id: UUID,
        mode: Literal["incremental", "rebuild"] = "incremental",
    ) -> SemanticIndexResponse:
        key = (organization_id, owner_id)
        lock = self.locks.setdefault(key, asyncio.Lock())
        async with lock:
            snapshots = await self.sources.list_sources(organization_id, owner_id)
            documents = [document for snapshot in snapshots for document in snapshot.documents]
            expected_keys = {document.index_key for document in documents}
            existing = await self.memory.store.content_hashes(organization_id, owner_id)
            orphaned_keys = set(existing) - expected_keys
            orphaned_source_ids = {
                key.split(":", 2)[1] for key in orphaned_keys if _valid_index_key(key)
            }
            if mode == "rebuild":
                deleted_vectors = len(existing)
                await self.memory.store.delete(organization_id, owner_id)
            else:
                deleted_vectors = len(orphaned_keys)
                if orphaned_source_ids:
                    await self.memory.store.delete(
                        organization_id,
                        owner_id,
                        orphaned_source_ids,
                    )
            indexed = 0
            for start in range(0, len(documents), self.batch_size):
                indexed += await self.memory.index(documents[start : start + self.batch_size])
            remaining = await self.memory.store.content_hashes(organization_id, owner_id)
            origins = [snapshot.source.data_origin for snapshot in snapshots]
            return SemanticIndexResponse(
                mode=mode,
                source_documents=len(documents),
                indexed_documents=indexed,
                deleted_vectors=deleted_vectors,
                indexed_vectors=len(remaining),
                embedding_fingerprint=self.memory.store.model_fingerprint,
                data_origin=self.data_origin or _combined_origin(origins),
            )


def _valid_index_key(key: str) -> bool:
    parts = key.split(":", 2)
    if len(parts) != 3:
        return False
    try:
        UUID(parts[1])
    except ValueError:
        return False
    return True


def _combined_origin(origins: list[DataOrigin]) -> DataOrigin:
    if origins and all(origin is DataOrigin.DEMO for origin in origins):
        return DataOrigin.DEMO
    return DataOrigin.LIVE

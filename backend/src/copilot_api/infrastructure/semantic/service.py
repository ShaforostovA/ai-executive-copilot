from uuid import UUID

from copilot_api.infrastructure.semantic.interfaces import (
    EmbeddingProvider,
    SemanticDocument,
    SemanticResult,
    VectorStore,
)


class SemanticMemoryService:
    def __init__(self, embeddings: EmbeddingProvider, store: VectorStore) -> None:
        self.embeddings = embeddings
        self.store = store

    async def index(self, documents: list[SemanticDocument]) -> int:
        if not documents:
            return 0
        owners = {(document.tenant_id, document.owner_id) for document in documents}
        if len(owners) != 1:
            raise ValueError("One indexing batch must belong to one tenant/owner")
        tenant_id, owner_id = next(iter(owners))
        existing = await self.store.content_hashes(tenant_id, owner_id)
        changed = [
            document
            for document in documents
            if existing.get(document.source_id) != document.content_hash
        ]
        if not changed:
            return 0
        vectors = await self.embeddings.embed([document.text for document in changed])
        await self.store.upsert(changed, vectors)
        return len(changed)

    async def search(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        text: str,
        source_types: set[str] | None = None,
        limit: int = 10,
    ) -> list[SemanticResult]:
        vectors = await self.embeddings.embed([text])
        return await self.store.search(
            tenant_id,
            owner_id,
            vectors[0],
            source_types or set(),
            limit,
        )

    async def delete(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        source_ids: set[str] | None = None,
    ) -> None:
        await self.store.delete(tenant_id, owner_id, source_ids)

    async def rebuild(self, documents: list[SemanticDocument]) -> int:
        if not documents:
            return 0
        owners = {(document.tenant_id, document.owner_id) for document in documents}
        if len(owners) != 1:
            raise ValueError("One rebuild batch must belong to one tenant/owner")
        tenant_id, owner_id = next(iter(owners))
        await self.store.delete(tenant_id, owner_id)
        return await self.index(documents)

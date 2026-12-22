from dataclasses import dataclass
from uuid import UUID

from copilot_api.infrastructure.gigachat.usage import operation
from copilot_api.infrastructure.semantic.interfaces import (
    EmbeddingProvider,
    SemanticDocument,
    SemanticResult,
    VectorStore,
)


@dataclass
class IndexingMetrics:
    index_batches: int = 0
    indexed_documents: int = 0
    embedding_requests: int = 0
    upserted_documents: int = 0
    search_requests: int = 0
    delete_batches: int = 0
    rebuilds: int = 0
    failures: int = 0


class SemanticMemoryService:
    def __init__(self, embeddings: EmbeddingProvider, store: VectorStore) -> None:
        expected = embeddings.model_info.fingerprint
        actual = store.model_fingerprint
        if actual is not None and actual != expected:
            raise ValueError("Embedding model fingerprint mismatch")
        self.embeddings = embeddings
        self.store = store
        self.metrics = IndexingMetrics()

    async def index(self, documents: list[SemanticDocument]) -> int:
        if not documents:
            return 0
        self.metrics.index_batches += 1
        try:
            owners = {(document.organization_id, document.owner_id) for document in documents}
            if len(owners) != 1:
                raise ValueError("One indexing batch must belong to one tenant/owner")
            if len({document.index_key for document in documents}) != len(documents):
                raise ValueError("One indexing batch cannot contain duplicate index keys")
            tenant_id, owner_id = next(iter(owners))
            existing = await self.store.content_hashes(tenant_id, owner_id)
            changed = [
                document
                for document in documents
                if existing.get(document.index_key) != document.content_hash
            ]
            if not changed:
                return 0
            self.metrics.embedding_requests += 1
            with operation(tenant_id, owner_id, "index"):
                vectors = await self.embeddings.embed([document.content for document in changed])
            await self.store.upsert(changed, vectors)
            self.metrics.indexed_documents += len(changed)
            self.metrics.upserted_documents += len(changed)
            return len(changed)
        except Exception:
            self.metrics.failures += 1
            raise

    async def search(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        text: str,
        source_types: set[str] | None = None,
        limit: int = 10,
    ) -> list[SemanticResult]:
        self.metrics.search_requests += 1
        try:
            with operation(tenant_id, owner_id, "search"):
                vector = await self.embeddings.embed_query(text)
            return await self.store.search(
                tenant_id,
                owner_id,
                vector,
                source_types or set(),
                limit,
            )
        except Exception:
            self.metrics.failures += 1
            raise

    async def delete(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        source_ids: set[str] | None = None,
    ) -> None:
        self.metrics.delete_batches += 1
        try:
            await self.store.delete(tenant_id, owner_id, source_ids)
        except Exception:
            self.metrics.failures += 1
            raise

    async def rebuild(self, documents: list[SemanticDocument]) -> int:
        if not documents:
            return 0
        owners = {(document.organization_id, document.owner_id) for document in documents}
        if len(owners) != 1:
            raise ValueError("One rebuild batch must belong to one tenant/owner")
        tenant_id, owner_id = next(iter(owners))
        self.metrics.rebuilds += 1
        await self.store.delete(tenant_id, owner_id)
        return await self.index(documents)

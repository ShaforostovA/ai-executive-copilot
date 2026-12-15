import hashlib
import math
from collections import Counter
from uuid import UUID

from copilot_api.infrastructure.semantic.interfaces import (
    EmbeddingModelInfo,
    EmbeddingProvider,
    SemanticDocument,
    SemanticResult,
    VectorStore,
)


class MockEmbeddingProvider(EmbeddingProvider):
    def __init__(self, dimension: int = 16) -> None:
        self._dimension = dimension
        self.calls = 0

    @property
    def dimension(self) -> int:
        return self._dimension

    @property
    def model_info(self) -> EmbeddingModelInfo:
        return EmbeddingModelInfo(
            provider="deterministic-mock",
            model="token-hash-v1",
            revision="1",
            dimension=self.dimension,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        vectors = []
        for text in texts:
            vector = [0.0] * self._dimension
            counts = Counter(text.casefold().split())
            for token, count in counts.items():
                digest = hashlib.sha256(token.encode("utf-8")).digest()
                for index in range(self._dimension):
                    vector[index] += count * (1 if digest[index] % 2 else -1)
            norm = math.sqrt(sum(value * value for value in vector)) or 1.0
            vectors.append([value / norm for value in vector])
        return vectors


class InMemoryVectorStore(VectorStore):
    def __init__(self, dimension: int = 16, model_fingerprint: str | None = None) -> None:
        self.dimension = dimension
        self._model_fingerprint = model_fingerprint
        self.records: dict[tuple[UUID, UUID, str], tuple[SemanticDocument, list[float]]] = {}

    @property
    def model_fingerprint(self) -> str | None:
        return self._model_fingerprint

    async def upsert(
        self,
        documents: list[SemanticDocument],
        vectors: list[list[float]],
    ) -> None:
        if len(documents) != len(vectors):
            raise ValueError("Document/vector count mismatch")
        for document, vector in zip(documents, vectors, strict=True):
            if len(vector) != self.dimension:
                raise ValueError("Embedding dimension mismatch")
            key = (document.organization_id, document.owner_id, document.index_key)
            self.records[key] = (document.model_copy(deep=True), list(vector))

    async def search(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        vector: list[float],
        source_types: set[str],
        limit: int,
    ) -> list[SemanticResult]:
        if len(vector) != self.dimension:
            raise ValueError("Embedding dimension mismatch")
        results = []
        for (tenant, owner, _), (document, candidate) in self.records.items():
            if tenant != tenant_id or owner != owner_id:
                continue
            if source_types and document.source_type not in source_types:
                continue
            score = sum(left * right for left, right in zip(vector, candidate, strict=True))
            results.append(
                SemanticResult(
                    source_id=document.source_id,
                    source_type=document.source_type,
                    score=score,
                    content_hash=document.content_hash,
                    segment_id=document.segment_id,
                    start_time=document.start_time,
                    end_time=document.end_time,
                    metadata=document.metadata,
                )
            )
        return sorted(results, key=lambda item: item.score, reverse=True)[:limit]

    async def content_hashes(self, tenant_id: UUID, owner_id: UUID) -> dict[str, str]:
        return {
            index_key: document.content_hash
            for (tenant, owner, index_key), (document, _) in self.records.items()
            if tenant == tenant_id and owner == owner_id
        }

    async def delete(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        source_ids: set[str] | None = None,
    ) -> None:
        for key, (document, _) in list(self.records.items()):
            tenant, owner, _ = key
            if (
                tenant == tenant_id
                and owner == owner_id
                and (source_ids is None or document.source_id in source_ids)
            ):
                del self.records[key]

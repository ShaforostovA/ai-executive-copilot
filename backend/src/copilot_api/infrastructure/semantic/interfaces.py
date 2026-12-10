from abc import ABC, abstractmethod
from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field


class SemanticDocument(BaseModel):
    tenant_id: UUID
    owner_id: UUID
    source_id: str
    source_type: str
    content_hash: str = Field(min_length=64, max_length=64)
    text: str = Field(min_length=1)
    source_timestamp: datetime


class SemanticResult(BaseModel):
    source_id: str
    source_type: str
    score: float
    content_hash: str


class EmbeddingProvider(ABC):
    @property
    @abstractmethod
    def dimension(self) -> int:
        raise NotImplementedError

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError


class VectorStore(ABC):
    @abstractmethod
    async def upsert(
        self,
        documents: list[SemanticDocument],
        vectors: list[list[float]],
    ) -> None:
        raise NotImplementedError

    @abstractmethod
    async def search(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        vector: list[float],
        source_types: set[str],
        limit: int,
    ) -> list[SemanticResult]:
        raise NotImplementedError

    @abstractmethod
    async def content_hashes(self, tenant_id: UUID, owner_id: UUID) -> dict[str, str]:
        raise NotImplementedError

    @abstractmethod
    async def delete(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        source_ids: set[str] | None = None,
    ) -> None:
        raise NotImplementedError

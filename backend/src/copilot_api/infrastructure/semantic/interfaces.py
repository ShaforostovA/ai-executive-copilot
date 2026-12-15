import hashlib
import json
from abc import ABC, abstractmethod
from urllib.parse import quote
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field, JsonValue, model_validator


class SemanticDocument(BaseModel):
    organization_id: UUID
    owner_id: UUID
    source_id: str = Field(min_length=1)
    source_type: str = Field(min_length=1)
    content: str = Field(min_length=1)
    content_hash: str = Field(pattern=r"^[0-9a-f]{64}$")
    created_at: AwareDatetime
    updated_at: AwareDatetime
    metadata: dict[str, JsonValue] = Field(default_factory=dict)
    segment_id: str | None = None
    start_time: float | None = Field(default=None, ge=0)
    end_time: float | None = Field(default=None, ge=0)
    schema_version: int = Field(default=1, ge=1)

    @model_validator(mode="after")
    def validate_segment_timestamps(self) -> "SemanticDocument":
        if self.updated_at < self.created_at:
            raise ValueError("updated_at must not precede created_at")
        if (self.start_time is None) != (self.end_time is None):
            raise ValueError("Segment start_time and end_time must be set together")
        if self.start_time is not None:
            if self.segment_id is None:
                raise ValueError("Timed segments require segment_id")
            if self.end_time < self.start_time:
                raise ValueError("Segment end_time must not precede start_time")
        return self

    @property
    def index_key(self) -> str:
        return make_index_key(self.source_type, self.source_id, self.segment_id)


def make_index_key(source_type: str, source_id: str, segment_id: str | None) -> str:
    return ":".join(quote(part, safe="") for part in (source_type, source_id, segment_id or ""))


class SemanticResult(BaseModel):
    source_id: str
    source_type: str
    score: float
    content_hash: str
    segment_id: str | None = None
    start_time: float | None = None
    end_time: float | None = None
    metadata: dict[str, JsonValue] = Field(default_factory=dict)


class EmbeddingModelInfo(BaseModel):
    provider: str
    model: str
    revision: str
    dimension: int = Field(gt=0)
    index_schema_version: int = Field(default=1, ge=1)

    @property
    def fingerprint(self) -> str:
        canonical = json.dumps(
            {
                "provider": self.provider,
                "model": self.model,
                "revision": self.revision,
                "dimension": self.dimension,
                "index_schema_version": self.index_schema_version,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class EmbeddingProvider(ABC):
    @property
    @abstractmethod
    def dimension(self) -> int:
        raise NotImplementedError

    @property
    def model_info(self) -> EmbeddingModelInfo:
        return EmbeddingModelInfo(
            provider=type(self).__name__,
            model="unspecified",
            revision="1",
            dimension=self.dimension,
        )

    @abstractmethod
    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    async def embed_query(self, text: str) -> list[float]:
        return (await self.embed([text]))[0]


class VectorStore(ABC):
    @property
    def model_fingerprint(self) -> str | None:
        return None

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

import asyncio
from collections.abc import Callable
from uuid import UUID, uuid5

import httpx

from copilot_api.core.config import Settings
from copilot_api.infrastructure.semantic.interfaces import (
    SemanticDocument,
    SemanticResult,
    VectorStore,
)

_POINT_NAMESPACE = UUID("55555555-5555-4555-8555-555555555555")
_METADATA_POINT_ID = uuid5(_POINT_NAMESPACE, "semantic-index-metadata")


class VectorStoreError(Exception):
    pass


class VectorStoreTemporaryError(VectorStoreError):
    pass


class VectorStoreConfigurationError(VectorStoreError):
    pass


class QdrantVectorStore(VectorStore):
    def __init__(
        self,
        base_url: str,
        collection: str,
        dimension: int,
        client: httpx.AsyncClient | None = None,
        max_concurrent: int = 2,
        max_attempts: int = 3,
        retry_base_seconds: float = 0.05,
        retry_max_seconds: float = 1.0,
        timeout_seconds: float = 5.0,
        sleeper: Callable[[float], None] | None = None,
        model_fingerprint: str | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.collection = collection
        self.dimension = dimension
        self._client = client or httpx.AsyncClient(timeout=httpx.Timeout(timeout_seconds))
        self._owns_client = client is None
        self._semaphore = asyncio.Semaphore(max_concurrent)
        self._collection_lock = asyncio.Lock()
        self._collection_ready = False
        self.max_attempts = max_attempts
        self.retry_base_seconds = retry_base_seconds
        self.retry_max_seconds = retry_max_seconds
        self.sleeper = sleeper
        self.retry_count = 0
        self._model_fingerprint = model_fingerprint

    @property
    def model_fingerprint(self) -> str | None:
        return self._model_fingerprint

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        dimension: int,
        client: httpx.AsyncClient | None = None,
        model_fingerprint: str | None = None,
    ) -> "QdrantVectorStore":
        return cls(
            str(settings.qdrant_url),
            settings.qdrant_collection,
            dimension,
            client=client,
            max_concurrent=settings.qdrant_max_concurrent,
            timeout_seconds=settings.qdrant_timeout_seconds,
            model_fingerprint=model_fingerprint,
        )

    async def __aenter__(self) -> "QdrantVectorStore":
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def healthcheck(self) -> None:
        await self._ensure_collection()
        await self._request("GET", f"/collections/{self.collection}")

    async def upsert(
        self,
        documents: list[SemanticDocument],
        vectors: list[list[float]],
    ) -> None:
        if len(documents) != len(vectors):
            raise ValueError("Document/vector count mismatch")
        if not documents:
            return
        for vector in vectors:
            if len(vector) != self.dimension:
                raise ValueError("Embedding dimension mismatch")
        await self._ensure_collection()
        points = [
            {
                "id": str(
                    uuid5(
                        _POINT_NAMESPACE,
                        f"{document.organization_id}:{document.owner_id}:{document.index_key}",
                    )
                ),
                "vector": vector,
                "payload": {
                    "organization_id": str(document.organization_id),
                    "owner_id": str(document.owner_id),
                    "index_key": document.index_key,
                    "source_id": document.source_id,
                    "source_type": document.source_type,
                    "content_hash": document.content_hash,
                    "created_at": document.created_at.isoformat(),
                    "updated_at": document.updated_at.isoformat(),
                    "metadata": document.metadata,
                    "segment_id": document.segment_id,
                    "start_time": document.start_time,
                    "end_time": document.end_time,
                    "schema_version": document.schema_version,
                },
            }
            for document, vector in zip(documents, vectors, strict=True)
        ]
        await self._request(
            "PUT", f"/collections/{self.collection}/points?wait=true", json={"points": points}
        )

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
        await self._ensure_collection()
        response = await self._request(
            "POST",
            f"/collections/{self.collection}/points/query",
            json={
                "query": vector,
                "limit": limit,
                "filter": _owner_filter(tenant_id, owner_id, source_types),
                "with_payload": True,
            },
        )
        return [
            SemanticResult(
                source_id=item["payload"]["source_id"],
                source_type=item["payload"]["source_type"],
                score=float(item["score"]),
                content_hash=item["payload"]["content_hash"],
                segment_id=item["payload"].get("segment_id"),
                start_time=item["payload"].get("start_time"),
                end_time=item["payload"].get("end_time"),
                metadata=item["payload"].get("metadata", {}),
            )
            for item in response.get("result", {}).get("points", [])
        ]

    async def content_hashes(self, tenant_id: UUID, owner_id: UUID) -> dict[str, str]:
        await self._ensure_collection()
        result: dict[str, str] = {}
        offset = None
        while True:
            response = await self._request(
                "POST",
                f"/collections/{self.collection}/points/scroll",
                json={
                    "filter": _owner_filter(tenant_id, owner_id),
                    "with_payload": True,
                    "limit": 100,
                    "offset": offset,
                },
            )
            result.update(
                {
                    item["payload"]["index_key"]: item["payload"]["content_hash"]
                    for item in response.get("result", {}).get("points", [])
                }
            )
            offset = response.get("result", {}).get("next_page_offset")
            if offset is None:
                return result

    async def delete(
        self,
        tenant_id: UUID,
        owner_id: UUID,
        source_ids: set[str] | None = None,
    ) -> None:
        if source_ids is not None and not source_ids:
            return
        await self._ensure_collection()
        await self._request(
            "POST",
            f"/collections/{self.collection}/points/delete?wait=true",
            json={"filter": _owner_filter(tenant_id, owner_id, source_ids=source_ids)},
        )

    async def _ensure_collection(self) -> None:
        if self._collection_ready:
            return
        async with self._collection_lock:
            if self._collection_ready:
                return
            try:
                existing = await self._request(
                    "GET", f"/collections/{self.collection}", allow_not_found=True
                )
                if existing is not None:
                    configured_size = existing["result"]["config"]["params"]["vectors"]["size"]
                    if configured_size != self.dimension:
                        raise VectorStoreConfigurationError("Qdrant collection dimension mismatch")
                else:
                    await self._request(
                        "PUT",
                        f"/collections/{self.collection}",
                        json={"vectors": {"size": self.dimension, "distance": "Cosine"}},
                    )
                await self._request(
                    "PUT",
                    f"/collections/{self.collection}/index",
                    json={
                        "field_name": "organization_id",
                        "field_schema": {"type": "keyword", "is_tenant": True},
                    },
                )
                for field in ("owner_id", "source_type", "source_id"):
                    await self._request(
                        "PUT",
                        f"/collections/{self.collection}/index",
                        json={"field_name": field, "field_schema": {"type": "keyword"}},
                    )
                await self._ensure_model_metadata()
            except (KeyError, TypeError, ValueError) as exc:
                raise VectorStoreConfigurationError("Invalid Qdrant collection metadata") from exc
            self._collection_ready = True

    async def _ensure_model_metadata(self) -> None:
        if self._model_fingerprint is None:
            return
        existing = await self._request(
            "GET",
            f"/collections/{self.collection}/points/{_METADATA_POINT_ID}",
            allow_not_found=True,
        )
        if existing is not None:
            if (
                existing["result"]["payload"].get("embedding_fingerprint")
                != self._model_fingerprint
            ):
                raise VectorStoreConfigurationError("Embedding model fingerprint mismatch")
            return
        page = await self._request(
            "POST",
            f"/collections/{self.collection}/points/scroll",
            json={"limit": 1, "with_payload": False},
        )
        if page.get("result", {}).get("points"):
            raise VectorStoreConfigurationError(
                "Cannot verify embedding model of legacy vectors; rebuild into a new collection"
            )
        await self._request(
            "PUT",
            f"/collections/{self.collection}/points?wait=true",
            json={
                "points": [
                    {
                        "id": str(_METADATA_POINT_ID),
                        "vector": [0.0] * self.dimension,
                        "payload": {
                            "source_id": "embedding",
                            "source_type": "index_metadata",
                            "embedding_fingerprint": self._model_fingerprint,
                        },
                    }
                ]
            },
        )

    async def _request(
        self,
        method: str,
        path: str,
        json: dict | None = None,
        allow_not_found: bool = False,
    ) -> dict:
        async with self._semaphore:
            for attempt in range(1, self.max_attempts + 1):
                try:
                    response = await self._client.request(
                        method, f"{self.base_url}{path}", json=json
                    )
                except (httpx.TimeoutException, httpx.RequestError) as exc:
                    if attempt == self.max_attempts:
                        raise VectorStoreTemporaryError("Qdrant request failed") from exc
                    self.retry_count += 1
                    await self._backoff(attempt)
                    continue
                if allow_not_found and response.status_code == 404:
                    return None
                if response.status_code in {429, 500, 502, 503, 504}:
                    if attempt == self.max_attempts:
                        raise VectorStoreTemporaryError("Qdrant is temporarily unavailable")
                    self.retry_count += 1
                    await self._backoff(attempt, response)
                    continue
                if response.status_code >= 400:
                    raise VectorStoreError(
                        f"Qdrant request failed with status {response.status_code}"
                    )
                try:
                    return response.json()
                except ValueError as exc:
                    raise VectorStoreError("Qdrant returned invalid JSON") from exc
        raise VectorStoreTemporaryError("Qdrant retry budget exceeded")

    async def _backoff(self, attempt: int, response: httpx.Response | None = None) -> None:
        delay = min(self.retry_max_seconds, self.retry_base_seconds * (2 ** (attempt - 1)))
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                delay = min(self.retry_max_seconds, max(delay, float(retry_after)))
        if self.sleeper is not None:
            self.sleeper(delay)
        else:
            await asyncio.sleep(delay)


def _owner_filter(
    tenant_id: UUID,
    owner_id: UUID,
    source_types: set[str] | None = None,
    source_ids: set[str] | None = None,
) -> dict:
    must = [
        {"key": "organization_id", "match": {"value": str(tenant_id)}},
        {"key": "owner_id", "match": {"value": str(owner_id)}},
    ]
    if source_types:
        must.append({"key": "source_type", "match": {"any": sorted(source_types)}})
    if source_ids:
        must.append({"key": "source_id", "match": {"any": sorted(source_ids)}})
    return {"must": must}

import os
from datetime import UTC, datetime
from uuid import UUID, uuid4

import httpx
import pytest

from copilot_api.infrastructure.semantic.interfaces import SemanticDocument
from copilot_api.infrastructure.semantic.qdrant import (
    QdrantVectorStore,
    VectorStoreConfigurationError,
)

QDRANT_URL = os.getenv("COPILOT_TEST_QDRANT_URL")
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OTHER_TENANT = UUID("33333333-3333-4333-8333-333333333333")
OWNER = UUID("22222222-2222-4222-8222-222222222222")
OTHER_OWNER = UUID("44444444-4444-4444-8444-444444444444")
TIMESTAMP = datetime(2026, 12, 14, tzinfo=UTC)

pytestmark = pytest.mark.skipif(
    QDRANT_URL is None,
    reason="Set COPILOT_TEST_QDRANT_URL to run disposable local Qdrant tests.",
)


def document(
    source_id: str,
    source_type: str = "yandex_email",
    tenant_id: UUID = TENANT,
    owner_id: UUID = OWNER,
    content_hash: str = "a" * 64,
) -> SemanticDocument:
    return SemanticDocument(
        organization_id=tenant_id,
        owner_id=owner_id,
        source_id=source_id,
        source_type=source_type,
        content_hash=content_hash,
        content="synthetic text",
        created_at=TIMESTAMP,
        updated_at=TIMESTAMP,
    )


@pytest.mark.asyncio
async def test_qdrant_lifecycle_and_owner_isolation() -> None:
    collection = f"test_rc6_{uuid4().hex}"
    async with httpx.AsyncClient(base_url=QDRANT_URL, timeout=5.0) as client:
        store = QdrantVectorStore(
            QDRANT_URL,
            collection,
            2,
            client=client,
            model_fingerprint="synthetic-model-v1",
        )
        documents = [
            document("mail-1"),
            document("calendar-1", "yandex_calendar", content_hash="b" * 64),
            document("other-tenant", tenant_id=OTHER_TENANT),
            document("other-owner", owner_id=OTHER_OWNER),
        ]
        vectors = [[1.0, 0.0], [0.0, 1.0], [1.0, 0.0], [1.0, 0.0]]
        try:
            await store.upsert(documents, vectors)
            await store.healthcheck()
            assert await store.content_hashes(TENANT, OWNER) == {
                document.index_key: document.content_hash for document in documents[:2]
            }
            results = await store.search(TENANT, OWNER, [1.0, 0.0], set(), 10)
            assert [result.source_id for result in results] == ["mail-1", "calendar-1"]
            calendar_results = await store.search(
                TENANT, OWNER, [1.0, 0.0], {"yandex_calendar"}, 10
            )
            assert [result.source_id for result in calendar_results] == ["calendar-1"]
            other_tenant_results = await store.search(OTHER_TENANT, OWNER, [1.0, 0.0], set(), 10)
            assert other_tenant_results[0].source_id == "other-tenant"

            changed = document("mail-1", content_hash="c" * 64)
            await store.upsert([changed], [[0.5, 0.5]])
            assert await store.content_hashes(TENANT, OWNER) == {
                documents[0].index_key: "c" * 64,
                documents[1].index_key: "b" * 64,
            }
            scroll = await client.post(
                f"/collections/{collection}/points/scroll",
                json={"limit": 100, "with_payload": False},
            )
            assert len(scroll.json()["result"]["points"]) == 5

            await store.delete(TENANT, OWNER, {"mail-1"})
            assert await store.content_hashes(TENANT, OWNER) == {
                documents[1].index_key: "b" * 64,
            }
            assert await store.content_hashes(OTHER_TENANT, OWNER) == {
                documents[2].index_key: "a" * 64,
            }
            assert await store.content_hashes(TENANT, OTHER_OWNER) == {
                documents[3].index_key: "a" * 64,
            }

            wrong_model = QdrantVectorStore(
                QDRANT_URL,
                collection,
                2,
                client=client,
                model_fingerprint="different-model",
            )
            with pytest.raises(VectorStoreConfigurationError, match="fingerprint mismatch"):
                await wrong_model.upsert([document("wrong-model")], [[1.0, 0.0]])

            incompatible = QdrantVectorStore(QDRANT_URL, collection, 3, client=client)
            with pytest.raises(VectorStoreConfigurationError):
                await incompatible.upsert([document("wrong-dimension")], [[1.0, 0.0, 0.0]])
        finally:
            response = await client.delete(f"/collections/{collection}")
            assert response.status_code == 200

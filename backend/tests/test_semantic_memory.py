import hashlib
from datetime import UTC, datetime
from uuid import UUID

import pytest

from copilot_api.infrastructure.semantic.interfaces import SemanticDocument
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.service import SemanticMemoryService

TENANT_A = UUID("11111111-1111-4111-8111-111111111111")
TENANT_B = UUID("33333333-3333-4333-8333-333333333333")
OWNER_A = UUID("22222222-2222-4222-8222-222222222222")
OWNER_B = UUID("44444444-4444-4444-8444-444444444444")


def document(
    source_id: str,
    text: str,
    source_type: str = "yandex_email",
    tenant_id: UUID = TENANT_A,
    owner_id: UUID = OWNER_A,
) -> SemanticDocument:
    return SemanticDocument(
        tenant_id=tenant_id,
        owner_id=owner_id,
        source_id=source_id,
        source_type=source_type,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        text=text,
        source_timestamp=datetime(2026, 12, 10, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_incremental_index_and_tenant_owner_isolation() -> None:
    embeddings = MockEmbeddingProvider()
    store = InMemoryVectorStore()
    service = SemanticMemoryService(embeddings, store)
    first = document("mail-1", "срочный бюджетный дедлайн")
    second = document("calendar-1", "стратегическая встреча", "yandex_calendar")

    assert await service.index([first, second]) == 2
    assert embeddings.calls == 1
    assert await service.index([first, second]) == 0
    assert embeddings.calls == 1

    changed = document("mail-1", "срочный бюджетный дедлайн перенесен")
    assert await service.index([changed, second]) == 1
    assert embeddings.calls == 2
    assert (await service.search(TENANT_A, OWNER_A, "дедлайн"))[0].source_id == "mail-1"
    assert await service.search(TENANT_B, OWNER_A, "дедлайн") == []
    assert await service.search(TENANT_A, OWNER_B, "дедлайн") == []


@pytest.mark.asyncio
async def test_source_filter_delete_and_rebuild() -> None:
    embeddings = MockEmbeddingProvider()
    store = InMemoryVectorStore()
    service = SemanticMemoryService(embeddings, store)
    documents = [
        document("mail-1", "бюджетный отчет"),
        document("calendar-1", "стратегическая встреча", "yandex_calendar"),
    ]
    await service.index(documents)

    filtered = await service.search(TENANT_A, OWNER_A, "встреча", {"yandex_calendar"})
    assert [item.source_id for item in filtered] == ["calendar-1"]
    await service.delete(TENANT_A, OWNER_A, {"mail-1"})
    assert set(await store.content_hashes(TENANT_A, OWNER_A)) == {"calendar-1"}
    assert await service.rebuild(documents) == 2
    assert set(await store.content_hashes(TENANT_A, OWNER_A)) == {"mail-1", "calendar-1"}


@pytest.mark.asyncio
async def test_mixed_tenant_batch_and_dimension_mismatch_rejected() -> None:
    service = SemanticMemoryService(MockEmbeddingProvider(), InMemoryVectorStore())
    with pytest.raises(ValueError, match="one tenant/owner"):
        await service.index([document("a", "A"), document("b", "B", tenant_id=TENANT_B)])

    store = InMemoryVectorStore(dimension=8)
    with pytest.raises(ValueError, match="dimension mismatch"):
        await store.upsert([document("a", "A")], [[0.0] * 16])

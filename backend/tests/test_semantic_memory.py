import hashlib
from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import ValidationError

from copilot_api.infrastructure.semantic.interfaces import SemanticDocument
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.service import SemanticMemoryService

TENANT_A = UUID("11111111-1111-4111-8111-111111111111")
TENANT_B = UUID("33333333-3333-4333-8333-333333333333")
OWNER_A = UUID("22222222-2222-4222-8222-222222222222")
OWNER_B = UUID("44444444-4444-4444-8444-444444444444")
TIMESTAMP = datetime(2026, 12, 10, tzinfo=UTC)


def document(
    source_id: str,
    text: str,
    source_type: str = "yandex_email",
    tenant_id: UUID = TENANT_A,
    owner_id: UUID = OWNER_A,
    segment_id: str | None = None,
    start_time: float | None = None,
    end_time: float | None = None,
) -> SemanticDocument:
    return SemanticDocument(
        organization_id=tenant_id,
        owner_id=owner_id,
        source_id=source_id,
        source_type=source_type,
        content=text,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
        created_at=TIMESTAMP,
        updated_at=TIMESTAMP,
        segment_id=segment_id,
        start_time=start_time,
        end_time=end_time,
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
    assert service.metrics.index_batches == 3
    assert service.metrics.indexed_documents == 3
    assert service.metrics.embedding_requests == 2
    assert service.metrics.search_requests == 3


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
    assert set(await store.content_hashes(TENANT_A, OWNER_A)) == {
        documents[1].index_key,
    }
    assert await service.rebuild(documents) == 2
    assert set(await store.content_hashes(TENANT_A, OWNER_A)) == {
        documents[0].index_key,
        documents[1].index_key,
    }
    assert service.metrics.delete_batches == 1
    assert service.metrics.rebuilds == 1


@pytest.mark.asyncio
async def test_transcript_segments_are_independent_and_deleted_with_source() -> None:
    store = InMemoryVectorStore()
    service = SemanticMemoryService(MockEmbeddingProvider(), store)
    segments = [
        document(
            "meeting-1",
            "первый фрагмент",
            "transcript_segment",
            segment_id="segment-1",
            start_time=1.25,
            end_time=4.5,
        ),
        document(
            "meeting-1",
            "второй фрагмент",
            "transcript_segment",
            segment_id="segment-2",
            start_time=4.5,
            end_time=8.0,
        ),
    ]
    assert await service.index(segments) == 2
    assert len(await store.content_hashes(TENANT_A, OWNER_A)) == 2
    result = (await service.search(TENANT_A, OWNER_A, "первый"))[0]
    assert result.segment_id == "segment-1"
    assert result.start_time == 1.25
    assert result.end_time == 4.5

    await service.delete(TENANT_A, OWNER_A, {"meeting-1"})
    assert await store.content_hashes(TENANT_A, OWNER_A) == {}


@pytest.mark.asyncio
async def test_mixed_tenant_batch_and_dimension_mismatch_rejected() -> None:
    service = SemanticMemoryService(MockEmbeddingProvider(), InMemoryVectorStore())
    with pytest.raises(ValueError, match="one tenant/owner"):
        await service.index([document("a", "A"), document("b", "B", tenant_id=TENANT_B)])

    store = InMemoryVectorStore(dimension=8)
    with pytest.raises(ValueError, match="dimension mismatch"):
        await store.upsert([document("a", "A")], [[0.0] * 16])


@pytest.mark.asyncio
async def test_failed_embedding_is_counted_without_upsert() -> None:
    class FailingEmbeddingProvider(MockEmbeddingProvider):
        async def embed(self, texts: list[str]) -> list[list[float]]:
            self.calls += 1
            raise RuntimeError("synthetic embedding failure")

    embeddings = FailingEmbeddingProvider()
    store = InMemoryVectorStore()
    service = SemanticMemoryService(embeddings, store)
    with pytest.raises(RuntimeError, match="synthetic"):
        await service.index([document("mail-1", "text")])
    assert store.records == {}
    assert service.metrics.embedding_requests == 1
    assert service.metrics.upserted_documents == 0
    assert service.metrics.failures == 1


def test_document_rejects_naive_or_inconsistent_timestamps() -> None:
    with pytest.raises(ValidationError):
        SemanticDocument.model_validate(
            document("a", "A").model_dump() | {"created_at": datetime(2026, 12, 10)}
        )
    with pytest.raises(ValidationError):
        SemanticDocument(
            organization_id=TENANT_A,
            owner_id=OWNER_A,
            source_id="meeting-1",
            source_type="transcript_segment",
            content="text",
            content_hash="a" * 64,
            created_at=TIMESTAMP,
            updated_at=TIMESTAMP,
            segment_id="segment-1",
            start_time=5.0,
            end_time=4.0,
        )


@pytest.mark.asyncio
async def test_index_key_escapes_delimiters_and_duplicate_batch_is_rejected() -> None:
    first = document("c", "A", source_type="a:b")
    second = document("b:c", "B", source_type="a")
    assert first.index_key != second.index_key

    service = SemanticMemoryService(MockEmbeddingProvider(), InMemoryVectorStore())
    with pytest.raises(ValueError, match="duplicate index keys"):
        await service.index([first, first])

from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from copilot_api.infrastructure.semantic.local import InMemorySemanticSourceRepository
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.orchestration import SemanticIndexingService
from copilot_api.infrastructure.semantic.search import SemanticSearchService
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.infrastructure.semantic.sources import (
    map_source_to_documents,
    normalize_indexing_text,
    segment_indexing_text,
)
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import SourceDetail

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("22222222-2222-4222-8222-222222222222")
OTHER_OWNER = UUID("44444444-4444-4444-8444-444444444444")
TIMESTAMP = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


def source(
    text: str,
    *,
    source_id: UUID | None = None,
    source_type: str = "yandex_email",
    owner_id: UUID = OWNER,
) -> SourceDetail:
    return SourceDetail(
        source_id=source_id or uuid4(),
        tenant_id=TENANT,
        owner_id=owner_id,
        external_id=f"external-{uuid4()}",
        source_type=source_type,
        title="DEMO: Срок согласования бюджета",
        content=text,
        source_timestamp=TIMESTAMP,
        source_url=None,
        data_origin=DataOrigin.DEMO,
    )


def services(sources: list[SourceDetail]):
    repository = InMemorySemanticSourceRepository(sources)
    embeddings = MockEmbeddingProvider()
    memory = SemanticMemoryService(embeddings, InMemoryVectorStore())
    indexing = SemanticIndexingService(repository, memory, {}, DataOrigin.DEMO)
    search = SemanticSearchService(repository, memory, DataOrigin.DEMO)
    return repository, embeddings, indexing, search


def test_normalization_segmentation_and_stable_hash() -> None:
    assert normalize_indexing_text("  Согласование\u00a0бюджета\r\n  до\u00a0пятницы  ") == (
        "Согласование бюджета\nдо пятницы"
    )
    text = "Первое предложение. Второе предложение. " * 20
    segments = segment_indexing_text(text, max_chars=120, overlap_chars=20)
    assert len(segments) > 1
    assert all(len(segment) <= 120 for segment in segments)
    first = map_source_to_documents(
        source(text),
        created_at=TIMESTAMP,
        updated_at=TIMESTAMP,
        max_segment_chars=120,
        overlap_chars=20,
    )
    repeated = map_source_to_documents(
        source(text, source_id=UUID(first[0].source_id)),
        created_at=TIMESTAMP,
        updated_at=TIMESTAMP,
        max_segment_chars=120,
        overlap_chars=20,
    )
    assert [document.index_key for document in first] == [
        document.index_key for document in repeated
    ]
    assert [document.content_hash for document in first] == [
        document.content_hash for document in repeated
    ]
    assert all(document.segment_id for document in first)


@pytest.mark.asyncio
async def test_incremental_reconciliation_search_and_deleted_sources() -> None:
    mail = source("Согласовать бюджет до пятницы и назначить ответственного.")
    calendar = source(
        "Ревью производственного графика на завтра.",
        source_type="yandex_calendar",
    )
    foreign = source("Секретный документ другого пользователя.", owner_id=OTHER_OWNER)
    repository, embeddings, indexing, search = services([mail, calendar, foreign])

    first = await indexing.index(TENANT, OWNER)
    assert first.indexed_documents == 2
    assert first.indexed_vectors == 2
    assert first.data_origin is DataOrigin.DEMO
    assert embeddings.calls == 1

    assert (await indexing.index(TENANT, OWNER)).indexed_documents == 0
    assert embeddings.calls == 1
    hits = await search.search(TENANT, OWNER, "когда согласовать бюджет", limit=1)
    assert [hit.source.source_id for hit in hits] == [mail.source_id]
    assert hits[0].to_hit().snippet
    assert await search.search(TENANT, OTHER_OWNER, "секретный документ") == []
    calendar_only = await search.search(TENANT, OWNER, "бюджет", {"yandex_calendar"})
    assert calendar_only
    assert all(hit.source.source_type == "yandex_calendar" for hit in calendar_only)

    changed = mail.model_copy(update={"content": "Перенести согласование бюджета на понедельник."})
    repository.sources = [changed, calendar, foreign]
    assert await search.search(TENANT, OWNER, "согласовать бюджет", {"yandex_email"}) == []
    assert (await indexing.index(TENANT, OWNER)).indexed_documents == 1
    updated_hits = await search.search(TENANT, OWNER, "понедельник", {"yandex_email"})
    assert updated_hits[0].source.source_id == mail.source_id

    repository.sources = [calendar, foreign]
    reconciled = await indexing.index(TENANT, OWNER)
    assert reconciled.deleted_vectors == 1
    assert reconciled.indexed_vectors == 1
    assert await search.search(TENANT, OWNER, "понедельник", {"yandex_email"}) == []

    rebuilt = await indexing.index(TENANT, OWNER, "rebuild")
    assert rebuilt.deleted_vectors == 1
    assert rebuilt.indexed_documents == 1
    assert rebuilt.indexed_vectors == 1


@pytest.mark.asyncio
async def test_reconciliation_removes_orphaned_chunks() -> None:
    original = source("Длинное согласование. " * 150)
    repository, _, indexing, search = services([original])
    initial = await indexing.index(TENANT, OWNER)
    assert initial.source_documents > 2

    repository.sources = [original.model_copy(update={"content": "Короткое решение."})]
    reconciled = await indexing.index(TENANT, OWNER)
    assert reconciled.deleted_vectors == initial.source_documents
    assert reconciled.indexed_vectors == 1
    assert len(await search.search(TENANT, OWNER, "короткое решение")) == 1


@pytest.mark.asyncio
async def test_local_demo_fallback_never_bypasses_stale_vectors() -> None:
    original = source("Согласовать старый документ.")
    repository, _, indexing, search = services([original])
    search.local_fallback = True
    search.min_score = -1.0
    await indexing.index(TENANT, OWNER)

    repository.sources = [original.model_copy(update={"content": "Новый срок понедельник."})]
    assert await search.search(TENANT, OWNER, "новый срок", {"yandex_email"}) == []

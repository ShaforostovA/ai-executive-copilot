import asyncio
import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from copilot_api.core.config import Settings
from copilot_api.infrastructure.semantic.conversations import ConversationNotFoundError
from copilot_api.infrastructure.semantic.hooks import SemanticIndexHooks
from copilot_api.infrastructure.semantic.indexing_jobs import IndexingJob, IndexingOperation
from copilot_api.infrastructure.semantic.meetings import PostgresMeetingSemanticSourceRepository
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.postgres import PostgresSemanticSourceRepository
from copilot_api.infrastructure.semantic.postgres_conversations import (
    PostgresConversationRepository,
)
from copilot_api.infrastructure.semantic.postgres_indexing_jobs import PostgresIndexingJobRepository
from copilot_api.infrastructure.semantic.processor import SemanticIndexingJobProcessor
from copilot_api.infrastructure.semantic.rag import AssistantContextBuilder, MockAssistantProvider
from copilot_api.infrastructure.semantic.reconciliation import SemanticStartupReconciler
from copilot_api.infrastructure.semantic.search import SemanticSearchService
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.schemas.assistant import AssistantCitation, ConversationMessage
from copilot_api.services.indexing_worker import IndexingRunOutcome, IndexingWorker
from copilot_api.transcription.models import (
    MeetingMinutesRow,
    MeetingRecording,
    MeetingSpeaker,
    MinutesItem,
    MinutesItemSource,
    TranscriptSegmentRow,
)
from copilot_api.transcription.repository import MeetingRepository, Owner

BACKEND_DIRECTORY = Path(__file__).parents[2]
NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


@pytest.fixture(scope="session")
def database_url() -> str:
    value = os.getenv("COPILOT_TEST_DATABASE_URL")
    if value is None:
        pytest.skip("COPILOT_TEST_DATABASE_URL is required for PostgreSQL tests.")
    return value


@pytest.fixture(scope="session", autouse=True)
def migrate_database(database_url: str) -> None:
    environment = {**os.environ, "COPILOT_DATABASE_URL": database_url}
    for arguments in (("downgrade", "base"), ("upgrade", "head")):
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", *arguments],
            cwd=BACKEND_DIRECTORY,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )


@pytest_asyncio.fixture
async def db_session(database_url: str) -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(database_url, connect_args={"timeout": 2})
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE organizations CASCADE"))
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def owner(session: AsyncSession):
    from copilot_api.infrastructure.database.models import Organization, User

    organization = Organization(id=uuid4(), slug="rc6-persistence", name="RC6 persistence")
    user = User(
        id=uuid4(),
        organization_id=organization.id,
        email="owner@example.test",
        password_hash="synthetic-hash",
    )
    session.add_all((organization, user))
    await session.commit()
    return organization, user


def recording(owner) -> MeetingRecording:
    return MeetingRecording(
        id=uuid4(),
        organization_id=owner.organization_id,
        owner_id=owner.id,
        title="DEMO: производственное совещание",
        file_name="synthetic.wav",
        audio_format="wav",
        size_bytes=1000,
        storage_key=uuid4(),
        retention_policy="delete_after_processing",
        status="READY",
        stage="DONE",
        provider="mock",
        transcript_provider="mock",
        transcript_revision=1,
        meeting_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )


async def add_meeting(session: AsyncSession, owner) -> MeetingRecording:
    meeting = recording(owner)
    session.add(meeting)
    await session.flush()
    segment = TranscriptSegmentRow(
        id=uuid4(),
        recording_id=meeting.id,
        organization_id=meeting.organization_id,
        owner_id=meeting.owner_id,
        idx=0,
        start_ms=1250,
        end_ms=4500,
        speaker_label="S1",
        text="Обсудить остановку линии и сроки ремонта.",
        created_at=NOW,
    )
    session.add(segment)
    await session.flush()
    speaker = MeetingSpeaker(
        recording_id=meeting.id,
        label="S1",
        organization_id=meeting.organization_id,
        owner_id=meeting.owner_id,
        display_name="Мария",
    )
    minutes = MeetingMinutesRow(
        recording_id=meeting.id,
        organization_id=meeting.organization_id,
        owner_id=meeting.owner_id,
        summary="Решили ремонтировать линию в пятницу.",
        open_questions=["Кто ответственный за запчасти?"],
        generated_by="mock-rules",
        transcript_revision=1,
        generated_at=NOW,
        updated_at=NOW,
    )
    action = MinutesItem(
        id=uuid4(),
        recording_id=meeting.id,
        organization_id=meeting.organization_id,
        owner_id=meeting.owner_id,
        kind="action_item",
        position=0,
        text="Мария подготовит список запчастей до 20.12.2026.",
        assignee="Мария",
        due_date=date(2026, 12, 20),
        due_text="до 20.12.2026",
        origin="ai",
        review_status="proposed",
        created_at=NOW,
        updated_at=NOW,
    )
    rejected = MinutesItem(
        id=uuid4(),
        recording_id=meeting.id,
        organization_id=meeting.organization_id,
        owner_id=meeting.owner_id,
        kind="decision",
        position=1,
        text="Отклоненное решение.",
        origin="ai",
        review_status="rejected",
        created_at=NOW,
        updated_at=NOW,
    )
    await session.flush()
    source_link = MinutesItemSource(
        item_id=action.id,
        segment_id=segment.id,
        recording_id=meeting.id,
    )
    session.add_all((segment, speaker, minutes, action, rejected, source_link))
    return meeting


@pytest.mark.asyncio
async def test_meeting_mappers_and_fresh_rc8_citations(db_session: AsyncSession) -> None:
    organization, user = await owner(db_session)
    meeting = await add_meeting(db_session, user)
    await db_session.commit()
    repository = PostgresMeetingSemanticSourceRepository(db_session)
    snapshots = await repository.list_sources(organization.id, user.id)
    assert len(snapshots) == 1
    documents = snapshots[0].documents
    assert {document.source_type for document in documents} == {
        "transcript_segment",
        "meeting_minutes",
        "meeting_action_item",
    }
    segment = next(
        document for document in documents if document.source_type == "transcript_segment"
    )
    assert segment.start_time == 1.25
    assert segment.end_time == 4.5
    assert segment.metadata["mock_transcript"] is True
    action = next(
        document for document in documents if document.source_type == "meeting_action_item"
    )
    assert action.metadata["review_status"] == "proposed"
    assert action.metadata["due_date"] == "2026-12-20"
    assert action.metadata["source_segment_ids"]

    memory = SemanticMemoryService(MockEmbeddingProvider(), InMemoryVectorStore())
    await memory.index(documents)
    search = SemanticSearchService(repository, memory)
    hits = await search.search(organization.id, user.id, "запчасти", {"meeting_action_item"}, 3)
    assert len(hits) == 1
    assert hits[0].document.segment_id == action.segment_id
    assert hits[0].document.content_hash == action.content_hash

    request = AssistantContextBuilder().build(
        "Какие поручения необходимо выполнить на этой неделе?", hits, []
    )
    assert request.documents[0].source_type == "meeting_action_item"
    completion = await MockAssistantProvider().complete(request)
    assert not completion.insufficient_context
    assert completion.claims[0].citation_ids == ["citation-1"]

    await db_session.delete(meeting)
    await db_session.commit()
    assert await search.search(organization.id, user.id, "запчасти", {"meeting_action_item"}) == []


@pytest.mark.asyncio
async def test_outbox_generation_concurrent_claim_and_stale_delete(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    organization, user = await owner(db_session)
    now = datetime.now(UTC)
    job = IndexingJob(
        organization_id=organization.id,
        owner_id=user.id,
        source_type="meeting_recording",
        source_id=str(uuid4()),
        operation=IndexingOperation.UPSERT,
        content_hash="a" * 64,
        next_attempt_at=now,
        created_at=now,
        updated_at=now,
    )
    repository = PostgresIndexingJobRepository(db_session)
    first = await repository.enqueue(job)
    assert first.generation == 1
    assert (await repository.enqueue(job)).job_id == first.job_id

    engine = create_async_engine(database_url, connect_args={"timeout": 2})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as first_session, factory() as second_session:
        first_repo = PostgresIndexingJobRepository(first_session)
        second_repo = PostgresIndexingJobRepository(second_session)
        leased, other = await asyncio.gather(
            first_repo.claim("worker-1", now),
            second_repo.claim("worker-2", now),
        )
        assert (leased is None) != (other is None)
        leased = leased or other
        assert leased is not None
        assert leased.attempts == 1
        lease_owner = leased.lease_owner

    deleted = await repository.enqueue(
        job.model_copy(
            update={
                "operation": IndexingOperation.DELETE,
                "content_hash": "b" * 64,
            }
        )
    )
    assert deleted.generation == 2
    assert not await repository.is_current(leased)
    assert await repository.is_deleted_since(leased)

    class DeleteProcessor:
        def __init__(self) -> None:
            self.calls = 0

        async def delete(self, job):
            self.calls += 1

    processor = DeleteProcessor()
    worker = IndexingWorker(repository, processor)
    assert await worker._discard_stale(leased, lease_owner, now) == IndexingRunOutcome.STALE
    assert processor.calls == 1
    await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_expired_lease_cannot_finish_and_remains_recoverable(
    db_session: AsyncSession,
) -> None:
    organization, user = await owner(db_session)
    now = datetime.now(UTC)
    repository = PostgresIndexingJobRepository(db_session)
    queued = await repository.enqueue(
        IndexingJob(
            organization_id=organization.id,
            owner_id=user.id,
            source_type="meeting_recording",
            source_id=str(uuid4()),
            operation=IndexingOperation.UPSERT,
            content_hash="a" * 64,
            next_attempt_at=now,
            created_at=now,
            updated_at=now,
        )
    )
    leased = await repository.claim("worker-1", now)
    assert leased is not None
    expired = now + timedelta(seconds=301)
    assert not await repository.complete(
        leased.job_id, "worker-1", expired, lease_token=leased.lease_token
    )
    assert not await repository.retry(
        leased.job_id, "worker-1", expired, expired, lease_token=leased.lease_token
    )
    assert not await repository.fail(
        leased.job_id, "worker-1", expired, lease_token=leased.lease_token
    )
    assert not await repository.discard(
        leased.job_id, "worker-1", expired, lease_token=leased.lease_token
    )
    recovered = await repository.claim("worker-2", expired)
    assert recovered is not None and recovered.job_id == queued.job_id
    assert recovered.attempts == 2
    assert await repository.complete(
        recovered.job_id, "worker-2", expired, lease_token=recovered.lease_token
    )


@pytest.mark.asyncio
async def test_postgres_conversation_history_and_retention(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    now = [NOW]
    settings = Settings(
        _env_file=None,
        environment="test",
        assistant_max_conversations=2,
        assistant_max_messages_per_conversation=2,
        assistant_conversation_ttl_seconds=60,
    )
    repository = PostgresConversationRepository(
        async_sessionmaker(
            create_async_engine(database_url, connect_args={"timeout": 2}),
            expire_on_commit=False,
        ),
        settings,
        clock=lambda: now[0],
    )
    organization, user = await owner(db_session)
    first = await repository.get_or_create(organization.id, user.id, None)
    with pytest.raises(ConversationNotFoundError):
        await repository.get_or_create(uuid4(), uuid4(), first.conversation_id)

    for index in range(3):
        await repository.append(
            organization.id,
            user.id,
            first.conversation_id,
            ConversationMessage(
                message_id=uuid4(),
                role="user",
                content=f"question-{index}",
                created_at=now[0] + timedelta(seconds=index),
            ),
        )
    stored = await repository.get_or_create(organization.id, user.id, first.conversation_id)
    assert [message.content for message in stored.messages] == ["question-1", "question-2"]

    await repository.append(
        organization.id,
        user.id,
        first.conversation_id,
        ConversationMessage(
            message_id=uuid4(),
            role="assistant",
            content="Поручение из протокола.",
            created_at=now[0] + timedelta(seconds=3),
            citations=[
                AssistantCitation(
                    citation_id="citation-1",
                    source_id=uuid4(),
                    source_type="meeting_action_item",
                    title="Синтетический протокол",
                    snippet="Подготовить список запчастей.",
                    score=0.9,
                    source_timestamp=NOW,
                    source_url=None,
                    segment_id=str(uuid4()),
                    start_time=1.25,
                    end_time=4.5,
                )
            ],
        ),
    )
    with_citations = await repository.get_or_create(organization.id, user.id, first.conversation_id)
    assert with_citations.messages[-1].citations[0].start_time == 1.25

    now[0] += timedelta(seconds=3)
    second_user = type(user)(
        id=uuid4(),
        organization_id=organization.id,
        email="second-owner@example.test",
        password_hash="synthetic-hash",
    )
    db_session.add(second_user)
    await db_session.commit()
    other_owner = await repository.get_or_create(organization.id, second_user.id, None)
    await repository.get_or_create(organization.id, user.id, None)
    third = await repository.get_or_create(organization.id, user.id, None)
    assert other_owner.conversation_id != third.conversation_id
    assert first.conversation_id != third.conversation_id
    assert (
        await repository.get_or_create(organization.id, second_user.id, other_owner.conversation_id)
    ).conversation_id == other_owner.conversation_id
    with pytest.raises(ConversationNotFoundError):
        await repository.get_or_create(organization.id, user.id, first.conversation_id)
    conversations = await repository.list_conversations(organization.id, user.id)
    assert len(conversations) == 2
    await repository.append(
        organization.id,
        user.id,
        third.conversation_id,
        ConversationMessage(
            message_id=uuid4(),
            role="user",
            content="Persistent preview",
            created_at=now[0] + timedelta(seconds=4),
        ),
    )
    conversations = await repository.list_conversations(organization.id, user.id)
    assert conversations[0].conversation_id == third.conversation_id
    assert conversations[0].preview == "Persistent preview"
    await repository.delete(organization.id, second_user.id, other_owner.conversation_id)
    with pytest.raises(ConversationNotFoundError):
        await repository.get_or_create(organization.id, second_user.id, other_owner.conversation_id)

    now[0] += timedelta(minutes=2)
    with pytest.raises(ConversationNotFoundError):
        await repository.get_or_create(organization.id, user.id, third.conversation_id)


@pytest.mark.asyncio
async def test_transactional_rc8_outbox_and_stale_worker_delete(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    organization, user = await owner(db_session)
    meeting = await add_meeting(db_session, user)
    await db_session.commit()
    meeting_id = meeting.id
    organization_id, owner_id = organization.id, user.id
    hooks = SemanticIndexHooks()

    await hooks.minutes_changed(db_session, organization_id, owner_id, meeting_id)
    await db_session.rollback()
    engine = create_async_engine(database_url, connect_args={"timeout": 2})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        count = await session.scalar(text("SELECT count(*) FROM semantic_index_jobs"))
        assert count == 0

    await hooks.minutes_changed(db_session, organization_id, owner_id, meeting_id)
    await db_session.commit()

    class BlockingStore(InMemoryVectorStore):
        def __init__(self) -> None:
            super().__init__()
            self.block = False
            self.started = asyncio.Event()
            self.release = asyncio.Event()

        async def upsert(self, documents, vectors) -> None:
            if self.block:
                self.started.set()
                await self.release.wait()
            await super().upsert(documents, vectors)

    store = BlockingStore()
    processor = SemanticIndexingJobProcessor(
        factory,
        SemanticMemoryService(MockEmbeddingProvider(), store),
    )
    async with factory() as worker_session:
        worker = IndexingWorker(
            PostgresIndexingJobRepository(worker_session, manage_transactions=True), processor
        )
        assert (
            await asyncio.wait_for(worker.run_once("initial-worker"), timeout=5)
            == IndexingRunOutcome.SUCCEEDED
        )
        assert len(store.records) == 3

        minutes = await db_session.get(MeetingMinutesRow, meeting_id)
        minutes.summary = "Новая редакция протокола перед удалением."
        await hooks.minutes_changed(db_session, organization_id, owner_id, meeting_id)
        await db_session.commit()
        changed_job = (
            await db_session.execute(
                text(
                    "SELECT generation, source_type FROM semantic_index_jobs "
                    "WHERE source_id = :source_id ORDER BY generation DESC LIMIT 1"
                ),
                {"source_id": str(meeting_id)},
            )
        ).one()
        assert changed_job.generation == 2
        assert changed_job.source_type == "meeting_recording"

        store.block = True
        stale_task = asyncio.create_task(worker.run_once("stale-worker"))
        await asyncio.wait_for(store.started.wait(), timeout=2)

        key = await asyncio.wait_for(
            MeetingRepository(db_session, hooks).delete(
                Owner(organization_id, owner_id), meeting_id
            ),
            timeout=5,
        )
        assert key is not None
        async with factory() as delete_session:
            delete_worker = IndexingWorker(
                PostgresIndexingJobRepository(delete_session, manage_transactions=True), processor
            )
            assert (
                await asyncio.wait_for(delete_worker.run_once("delete-worker"), timeout=5)
                == IndexingRunOutcome.SUCCEEDED
            )
        assert store.records == {}

        store.release.set()
        assert await asyncio.wait_for(stale_task, timeout=2) == IndexingRunOutcome.STALE
        assert store.records == {}
    await engine.dispose()


@pytest.mark.asyncio
async def test_postgres_lease_recovery_after_worker_loss(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    organization, user = await owner(db_session)
    job = IndexingJob(
        organization_id=organization.id,
        owner_id=user.id,
        source_type="meeting_recording",
        source_id=str(uuid4()),
        operation=IndexingOperation.UPSERT,
        content_hash="c" * 64,
        next_attempt_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )
    await PostgresIndexingJobRepository(db_session).enqueue(job)
    await db_session.commit()
    engine = create_async_engine(database_url, connect_args={"timeout": 2})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as crashed_session, factory() as recovery_session:
        crashed = await PostgresIndexingJobRepository(crashed_session).claim(
            "crashed-worker", NOW, lease_seconds=1
        )
        assert crashed is not None
        recovered = await PostgresIndexingJobRepository(recovery_session).claim(
            "recovery-worker", NOW + timedelta(seconds=2)
        )
        assert recovered is not None
        assert recovered.job_id == crashed.job_id
        assert recovered.attempts == 2
        assert not await PostgresIndexingJobRepository(crashed_session).complete(
            crashed.job_id,
            "crashed-worker",
            NOW + timedelta(seconds=2),
            lease_token=crashed.lease_token,
        )
        assert await PostgresIndexingJobRepository(recovery_session).complete(
            recovered.job_id,
            "recovery-worker",
            NOW + timedelta(seconds=2),
            lease_token=recovered.lease_token,
        )
    await engine.dispose()


@pytest.mark.asyncio
async def test_rc6_downgrade_upgrade_preserves_business_data(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    from copilot_api.infrastructure.database.models import AnalysisResult
    from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
    from copilot_api.schemas.common import DataOrigin
    from copilot_api.schemas.dashboard import SourceDetail

    organization, user = await owner(db_session)
    source = await PostgresDashboardRepository(db_session).record_source_message(
        SourceDetail(
            source_id=uuid4(),
            tenant_id=organization.id,
            owner_id=user.id,
            external_id="migration-fixture",
            source_type="yandex_email",
            title="Synthetic migration email",
            content="Preserve this email and its analysis.",
            source_timestamp=NOW,
            source_url=None,
            data_origin=DataOrigin.DEMO,
        )
    )
    analysis_id = uuid4()
    db_session.add(
        AnalysisResult(
            id=analysis_id,
            organization_id=organization.id,
            owner_id=user.id,
            source_message_id=source.source_id,
            score=70,
            summary="Synthetic analysis",
            importance_reason="Migration fixture",
            next_step="Verify preservation",
            model="mock",
            data_origin="DEMO",
        )
    )
    await db_session.commit()
    expected = (user.id, source.source_id, analysis_id)
    environment = {**os.environ, "COPILOT_DATABASE_URL": database_url}
    for arguments in (("downgrade", "rc8_20261214_0001"),):
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", *arguments],
            cwd=BACKEND_DIRECTORY,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
    assert await db_session.scalar(text("SELECT count(*) FROM source_messages")) == 1
    assert await db_session.scalar(text("SELECT count(*) FROM analysis_results")) == 1
    await db_session.rollback()

    for arguments in (("upgrade", "head"), ("downgrade", "-1"), ("upgrade", "head")):
        subprocess.run(
            [sys.executable, "-m", "alembic", "-c", "alembic.ini", *arguments],
            cwd=BACKEND_DIRECTORY,
            env=environment,
            check=True,
            capture_output=True,
            text=True,
        )
    row = (
        await db_session.execute(
            text(
                "SELECT u.id, s.id, a.id FROM users u "
                "JOIN source_messages s ON s.owner_id = u.id "
                "JOIN analysis_results a ON a.source_message_id = s.id"
            )
        )
    ).one()
    assert row == expected
    assert await db_session.scalar(text("SELECT version_num FROM alembic_version")) == (
        "lite_20261223_01"
    )


@pytest.mark.asyncio
async def test_source_message_outbox_search_and_delete(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    from copilot_api.infrastructure.database.models import SourceMessage
    from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
    from copilot_api.schemas.common import DataOrigin
    from copilot_api.schemas.dashboard import SourceDetail

    organization, user = await owner(db_session)
    hooks = SemanticIndexHooks()
    repository = PostgresDashboardRepository(db_session, hooks)
    source = await repository.record_source_message(
        SourceDetail(
            source_id=uuid4(),
            tenant_id=organization.id,
            owner_id=user.id,
            external_id="source-outbox-fixture",
            source_type="yandex_email",
            title="Synthetic outbox email",
            content="Подготовить согласование договора до пятницы.",
            source_timestamp=NOW,
            source_url=None,
            data_origin=DataOrigin.DEMO,
        )
    )
    engine = create_async_engine(database_url, connect_args={"timeout": 2})
    factory = async_sessionmaker(engine, expire_on_commit=False)
    store = InMemoryVectorStore()
    processor = SemanticIndexingJobProcessor(
        factory,
        SemanticMemoryService(MockEmbeddingProvider(), store),
    )
    async with factory() as worker_session:
        worker = IndexingWorker(
            PostgresIndexingJobRepository(worker_session, manage_transactions=True),
            processor,
        )
        assert await worker.run_once("source-worker") == IndexingRunOutcome.SUCCEEDED
    assert len(store.records) == 1

    search = SemanticSearchService(
        PostgresSemanticSourceRepository(db_session),
        SemanticMemoryService(MockEmbeddingProvider(), store),
    )
    hits = await search.search(organization.id, user.id, "договора", {"yandex_email"}, 5)
    assert len(hits) == 1
    assert hits[0].source.source_id == source.source_id

    stored = await db_session.get(SourceMessage, source.source_id)
    await db_session.delete(stored)
    await hooks.source_deleted(db_session, organization.id, user.id, source.source_id)
    await db_session.commit()
    async with factory() as worker_session:
        worker = IndexingWorker(
            PostgresIndexingJobRepository(worker_session, manage_transactions=True),
            processor,
        )
        assert await worker.run_once("delete-worker") == IndexingRunOutcome.SUCCEEDED
    assert store.records == {}
    await engine.dispose()


@pytest.mark.asyncio
async def test_startup_reconciliation_restores_missing_index_without_duplicate_work(
    db_session: AsyncSession,
    database_url: str,
) -> None:
    from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
    from copilot_api.schemas.common import DataOrigin
    from copilot_api.schemas.dashboard import SourceDetail

    organization, user = await owner(db_session)
    source = await PostgresDashboardRepository(db_session).record_source_message(
        SourceDetail(
            source_id=uuid4(),
            tenant_id=organization.id,
            owner_id=user.id,
            external_id="reconciliation-fixture",
            source_type="yandex_email",
            title="Synthetic reconciliation email",
            content="Restore this synthetic source after a worker restart.",
            source_timestamp=NOW,
            source_url=None,
            data_origin=DataOrigin.DEMO,
        )
    )
    engine = create_async_engine(database_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    embeddings = MockEmbeddingProvider()
    store = InMemoryVectorStore(model_fingerprint=embeddings.model_info.fingerprint)
    memory = SemanticMemoryService(embeddings, store)
    reconciler = SemanticStartupReconciler(factory, memory)

    restored = await reconciler.reconcile()
    assert restored.owners == 1
    assert restored.source_documents == 1
    assert restored.indexed_documents == 1
    assert len(await store.content_hashes(organization.id, user.id)) == 1
    calls = embeddings.calls

    unchanged = await reconciler.reconcile()
    assert unchanged.indexed_documents == 0
    assert unchanged.deleted_vectors == 0
    assert embeddings.calls == calls

    restarted_store = InMemoryVectorStore(model_fingerprint=embeddings.model_info.fingerprint)
    restarted_embeddings = MockEmbeddingProvider()
    restarted = SemanticStartupReconciler(
        factory, SemanticMemoryService(restarted_embeddings, restarted_store)
    )
    assert (await restarted.reconcile()).indexed_documents == 1
    assert len(await restarted_store.content_hashes(organization.id, user.id)) == 1

    await db_session.execute(
        text("DELETE FROM source_messages WHERE id = :source_id"), {"source_id": source.source_id}
    )
    await db_session.commit()
    deleted = await restarted.reconcile()
    assert deleted.source_documents == 0
    assert deleted.indexed_documents == 0
    assert deleted.deleted_vectors == 1
    assert await restarted_store.content_hashes(organization.id, user.id) == {}

    with pytest.raises(ValueError, match="fingerprint mismatch"):
        SemanticMemoryService(
            MockEmbeddingProvider(dimension=32),
            restarted_store,
        )
    await engine.dispose()


@pytest.mark.asyncio
async def test_paused_memory_does_not_spend_index_attempts(db_session: AsyncSession) -> None:
    from copilot_api.core.config import Settings
    from copilot_api.infrastructure.database.models import SystemPolicy

    organization, user = await owner(db_session)
    now = datetime.now(UTC)
    policy = await db_session.get(SystemPolicy, 1)
    policy.config = {}
    await db_session.flush()
    repository = PostgresIndexingJobRepository(
        db_session, policy_settings=Settings(_env_file=None, deployment_profile="lite")
    )
    for operation in (IndexingOperation.UPSERT, IndexingOperation.DELETE):
        await repository.enqueue(
            IndexingJob(
                organization_id=organization.id,
                owner_id=user.id,
                source_type="meeting_recording",
                source_id=str(uuid4()),
                operation=operation,
                content_hash="a" * 64,
                next_attempt_at=now,
                created_at=now,
                updated_at=now,
            )
        )
    job = await repository.claim("worker", now)
    assert job and job.operation == IndexingOperation.DELETE
    assert await repository.claim("worker", now) is None

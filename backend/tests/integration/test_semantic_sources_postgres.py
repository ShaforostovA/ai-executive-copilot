import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from copilot_api.infrastructure.database.models import (
    CalendarCollection,
    CalendarEventRecord,
    Connection,
    Organization,
    SourceMessage,
    User,
)
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.orchestration import SemanticIndexingService
from copilot_api.infrastructure.semantic.postgres import PostgresSemanticSourceRepository
from copilot_api.infrastructure.semantic.search import SemanticSearchService
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.schemas.common import DataOrigin, IntegrationState

BACKEND_DIRECTORY = Path(__file__).parents[2]
TIMESTAMP = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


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


def source(
    organization_id,
    owner_id,
    source_type: str,
    title: str,
    content: str,
) -> SourceMessage:
    return SourceMessage(
        id=uuid4(),
        organization_id=organization_id,
        owner_id=owner_id,
        external_id=f"external-{uuid4()}",
        source_type=source_type,
        title=title,
        content=content,
        source_timestamp=TIMESTAMP,
        data_origin=DataOrigin.DEMO.value,
        created_at=TIMESTAMP,
    )


@pytest.mark.asyncio
async def test_postgres_source_mappers_and_fresh_search(db_session: AsyncSession) -> None:
    organization = Organization(id=uuid4(), slug="semantic-test", name="Semantic test")
    owner = User(
        id=uuid4(),
        organization_id=organization.id,
        email="owner@example.test",
        password_hash="synthetic-hash",
    )
    other = User(
        id=uuid4(),
        organization_id=organization.id,
        email="other@example.test",
        password_hash="synthetic-hash",
    )
    db_session.add_all((organization, owner, other))
    await db_session.flush()
    mail = source(
        organization.id,
        owner.id,
        "yandex_email",
        "Согласование бюджета",
        "Подготовить согласование до пятницы.",
    )
    calendar = source(
        organization.id,
        owner.id,
        "yandex_calendar",
        "Производственное ревью",
        "Обсудить производственный график.",
    )
    foreign = source(
        organization.id,
        other.id,
        "yandex_email",
        "Недоступный документ",
        "Содержимое другого владельца.",
    )
    connection = Connection(
        id=uuid4(),
        organization_id=organization.id,
        owner_id=owner.id,
        provider="yandex_calendar",
        status=IntegrationState.CONNECTED.value,
        detail="synthetic",
    )
    collection = CalendarCollection(
        id=uuid4(),
        connection_id=connection.id,
        calendar_id="calendar-1",
        href="synthetic-calendar",
        name="DEMO calendar",
        selected=True,
    )
    event = CalendarEventRecord(
        id=uuid4(),
        organization_id=organization.id,
        owner_id=owner.id,
        calendar_id=collection.id,
        source_message_id=calendar.id,
        uid="event-1",
        occurrence_id="event-1",
        resource_href="synthetic-event",
        content_hash="a" * 64,
        summary=calendar.title,
        start_at=TIMESTAMP,
        end_at=TIMESTAMP,
        time_zone="Europe/Moscow",
        created_at=TIMESTAMP,
        updated_at=datetime(2026, 12, 14, 11, 0, tzinfo=UTC),
    )
    db_session.add_all((mail, calendar, foreign, connection))
    await db_session.flush()
    db_session.add_all((collection, event))
    await db_session.commit()

    repository = PostgresSemanticSourceRepository(db_session)
    snapshots = await repository.list_sources(organization.id, owner.id)
    assert {snapshot.source.source_id for snapshot in snapshots} == {mail.id, calendar.id}
    calendar_snapshot = next(
        snapshot for snapshot in snapshots if snapshot.source.source_id == calendar.id
    )
    assert calendar_snapshot.updated_at == event.updated_at
    assert all(snapshot.documents for snapshot in snapshots)

    memory = SemanticMemoryService(MockEmbeddingProvider(), InMemoryVectorStore())
    indexing = SemanticIndexingService(repository, memory, {})
    search = SemanticSearchService(repository, memory)
    assert (await indexing.index(organization.id, owner.id)).indexed_vectors == 2
    hits = await search.search(organization.id, owner.id, "согласование", {"yandex_email"}, 1)
    assert [hit.source.source_id for hit in hits] == [mail.id]
    assert await repository.get_sources(organization.id, owner.id, {foreign.id}) == []

    # A stale Qdrant hit cannot make a deselected calendar visible to RAG.
    collection.selected = False
    await db_session.commit()
    assert await repository.get_sources(organization.id, owner.id, {calendar.id}) == []
    assert await search.search(organization.id, owner.id, "согласование", {"yandex_calendar"}) == []
    collection.selected = True
    await db_session.commit()
    assert len(await repository.get_sources(organization.id, owner.id, {calendar.id})) == 1
    await db_session.delete(mail)
    await db_session.commit()
    assert await search.search(organization.id, owner.id, "согласование", {"yandex_email"}) == []
    assert (await indexing.index(organization.id, owner.id)).deleted_vectors == 1

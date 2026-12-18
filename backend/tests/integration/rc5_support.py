"""Shared PostgreSQL fixtures for RC5 integration tests (imported explicitly by RC5 modules)."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
import pytest_asyncio
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from copilot_api.core.security import hash_password
from copilot_api.infrastructure.database.models import (
    AnalysisResult,
    CalendarCollection,
    CalendarEventRecord,
    Connection,
    Organization,
    SourceMessage,
    User,
)
from copilot_api.schemas.auth import Principal

BACKEND_DIRECTORY = Path(__file__).parents[2]
PASSWORD = "integration-test-password"


@pytest.fixture(scope="session")
def database_url() -> str:
    value = os.getenv("COPILOT_TEST_DATABASE_URL")
    if value is None:
        pytest.skip("COPILOT_TEST_DATABASE_URL is required for PostgreSQL tests.")
    return value


@pytest.fixture(scope="session")
def rc5_migrated(database_url: str) -> str:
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
    return database_url


@pytest_asyncio.fixture
async def session_factory(rc5_migrated: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(rc5_migrated, connect_args={"timeout": 2}, pool_size=10)
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE telegram_mock_messages, telegram_bot_state, auth_sessions, "
                "analysis_results, source_messages, connections, users, organizations CASCADE"
            )
        )
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def create_owner(
    factory: async_sessionmaker[AsyncSession],
    slug: str | None = None,
    email: str = "owner@example.test",
) -> Principal:
    slug = slug or f"rc5-{uuid4().hex[:8]}"
    organization = Organization(id=uuid4(), slug=slug, name=f"Synthetic {slug}")
    user = User(
        id=uuid4(),
        organization_id=organization.id,
        email=email,
        password_hash=hash_password(PASSWORD),
        is_active=True,
    )
    async with factory() as session:
        session.add_all((organization, user))
        await session.commit()
    return Principal(
        user_id=user.id,
        organization_id=organization.id,
        organization_slug=slug,
        email=email,
    )


async def add_analysis(
    factory: async_sessionmaker[AsyncSession],
    principal: Principal,
    *,
    score: int,
    title: str = "Synthetic subject",
    source_type: str = "yandex_email",
    created_at: datetime | None = None,
    source_timestamp: datetime | None = None,
    deadline_at: datetime | None = None,
    deadline_text: str | None = None,
) -> tuple[UUID, UUID]:
    source_id, analysis_id = uuid4(), uuid4()
    async with factory() as session:
        session.add(
            SourceMessage(
                id=source_id,
                organization_id=principal.organization_id,
                owner_id=principal.user_id,
                external_id=f"ext-{source_id}",
                source_type=source_type,
                title=title,
                content="Synthetic body that must never be sent to Telegram.",
                source_timestamp=source_timestamp or datetime.now(UTC),
                source_url=None,
                data_origin="DEMO",
            )
        )
        await session.flush()
        if source_type == "yandex_calendar":
            connection = await session.scalar(
                select(Connection).where(
                    Connection.owner_id == principal.user_id,
                    Connection.provider == "yandex_calendar",
                )
            )
            if not connection:
                connection = Connection(
                    owner_id=principal.user_id,
                    organization_id=principal.organization_id,
                    provider="yandex_calendar",
                    status="CONNECTED",
                    detail="fixture",
                )
                session.add(connection)
                await session.flush()
            calendar = CalendarCollection(
                connection_id=connection.id,
                calendar_id=str(source_id),
                href="/test/",
                name="test",
                selected=True,
            )
            session.add(calendar)
            await session.flush()
            when = source_timestamp or datetime.now(UTC)
            session.add(
                CalendarEventRecord(
                    organization_id=principal.organization_id,
                    owner_id=principal.user_id,
                    calendar_id=calendar.id,
                    source_message_id=source_id,
                    uid=str(source_id),
                    occurrence_id=str(source_id),
                    resource_href="/test/event.ics",
                    content_hash="a" * 64,
                    summary=title,
                    start_at=when,
                    end_at=when + timedelta(hours=1),
                    time_zone="UTC",
                )
            )
        session.add(
            AnalysisResult(
                id=analysis_id,
                organization_id=principal.organization_id,
                owner_id=principal.user_id,
                source_message_id=source_id,
                score=score,
                summary=f"Synthetic summary {score}",
                importance_reason=f"Synthetic reason {score}",
                next_step=f"Synthetic step {score}",
                model="rc5-fixture",
                data_origin="DEMO",
                deadline_at=deadline_at,
                deadline_text=deadline_text,
                **({"created_at": created_at} if created_at else {}),
            )
        )
        await session.commit()
    return source_id, analysis_id


async def add_connection(
    factory: async_sessionmaker[AsyncSession],
    principal: Principal,
    *,
    status: str = "CONNECTED",
    provider: str = "yandex_email",
) -> UUID:
    connection_id = uuid4()
    async with factory() as session:
        session.add(
            Connection(
                id=connection_id,
                organization_id=principal.organization_id,
                owner_id=principal.user_id,
                provider=provider,
                status=status,
                detail="Synthetic connection detail",
                data_origin="LIVE",
            )
        )
        await session.commit()
    return connection_id


def calendar_unavailable(text: str) -> bool:
    """Honest calendar placeholder: RC4 not merged (RC5 branch) or not connected (after merge)."""
    return "Календарь RC4 еще не объединен" in text or "Яндекс Календарь не подключен" in text

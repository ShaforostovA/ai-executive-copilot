"""Shared PostgreSQL fixtures for RC8.2 integration tests (synthetic data only)."""

import os
import subprocess
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import uuid4

import pytest
import pytest_asyncio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from copilot_api.core.security import hash_password
from copilot_api.infrastructure.database.models import Organization, User
from copilot_api.schemas.auth import Principal
from copilot_api.transcription.queue import PostgresJobSource, QueueConfig
from copilot_api.transcription.repository import MeetingRepository, NewRecording, Owner, Quotas
from copilot_api.transcription.storage import AudioStorage

sys.path.insert(0, str(Path(__file__).parents[1]))
from rc8_audio_fixtures import write_wav  # noqa: E402

BACKEND_DIRECTORY = Path(__file__).parents[2]
PASSWORD = "integration-test-password"
QUOTAS = Quotas(max_active=5, owner_quota_bytes=50 * 1024 * 1024, creates_per_hour=100)


def alembic(database_url: str, *arguments: str) -> None:
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *arguments],
        cwd=BACKEND_DIRECTORY,
        env={**os.environ, "COPILOT_DATABASE_URL": database_url},
        check=True,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="session")
def database_url() -> str:
    value = os.getenv("COPILOT_TEST_DATABASE_URL")
    if value is None:
        pytest.skip("COPILOT_TEST_DATABASE_URL is required for PostgreSQL tests.")
    return value


@pytest.fixture(scope="session")
def rc8_migrated(database_url: str) -> str:
    alembic(database_url, "downgrade", "base")
    alembic(database_url, "upgrade", "head")
    return database_url


@pytest_asyncio.fixture
async def factory(rc8_migrated: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(rc8_migrated, connect_args={"timeout": 5}, pool_size=20)
    async with engine.begin() as connection:
        await connection.execute(
            text(
                "TRUNCATE TABLE meeting_audio_deletions, auth_sessions, users, organizations CASCADE"
            )
        )
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


async def create_owner(
    factory: async_sessionmaker[AsyncSession], email: str = "owner@example.test"
) -> tuple[Principal, Owner]:
    slug = f"rc8-{uuid4().hex[:8]}"
    organization = Organization(id=uuid4(), slug=slug, name=f"Synthetic {slug}")
    user = User(
        id=uuid4(),
        organization_id=organization.id,
        email=email,
        password_hash=hash_password(PASSWORD),
        is_active=True,
    )
    async with factory() as session:
        session.add(organization)
        await session.flush()
        session.add(user)
        await session.commit()
    principal = Principal(
        user_id=user.id, organization_id=organization.id, organization_slug=slug, email=email
    )
    return principal, Owner(organization.id, user.id)


def new_recording(size: int = 1000, **overrides: object) -> NewRecording:
    values: dict[str, object] = {
        "title": "Синтетическая планерка",
        "file_name": "synthetic.wav",
        "audio_format": "wav",
        "size_bytes": size,
        "language": "ru",
        "diarize": True,
        "expected_speakers": None,
        "meeting_at": None,
        "meeting_timezone": None,
        "retention_policy": "keep_for_playback",
        "retention_hours": 72,
        "provider": "mock",
        "consent_text_version": "2026-12-14",
        "audio_leaves_infrastructure": False,
        "processor": None,
    }
    values.update(overrides)
    return NewRecording(**values)  # type: ignore[arg-type]


async def uploaded_recording(
    factory: async_sessionmaker[AsyncSession],
    owner: Owner,
    storage: AudioStorage,
    tmp: Path,
    seconds: float = 10.0,
    **overrides: object,
):  # noqa: ANN201
    """Create + store a synthetic WAV + queue a job, as the API does (without HTTP)."""
    wav = write_wav(tmp / f"{uuid4().hex}.wav", seconds, rate=8_000)
    data = wav.read_bytes()
    async with factory() as session:
        repository = MeetingRepository(session)
        recording = await repository.create_recording(
            owner, new_recording(len(data), **overrides), QUOTAS
        )
        token, _ = await repository.begin_upload(owner, recording.id, _stale())

        async def chunks():
            yield data

        from copilot_api.transcription.audio import UploadLimits

        received = await storage.receive(
            chunks(),
            token,
            file_name="synthetic.wav",
            expected_bytes=len(data),
            limits=UploadLimits(),
        )
        storage.commit(received.part_path, owner.organization_id, recording.storage_key)
        done = await repository.finish_upload(
            owner,
            recording.id,
            token,
            size_bytes=len(data),
            audio_format="wav",
            max_attempts=3,
        )
        assert done is not None
        return done


def _stale():  # noqa: ANN202
    from datetime import timedelta

    return timedelta(minutes=30)


def job_source(
    factory: async_sessionmaker[AsyncSession],
    storage: AudioStorage,
    worker: str = "worker-a",
    lease_seconds: int = 60,
    provider: str = "mock",
) -> PostgresJobSource:
    return PostgresJobSource(
        factory,
        storage,
        QueueConfig(
            worker_id=worker,
            provider=provider,
            lease_seconds=lease_seconds,
            retry_base_seconds=1,
            retry_max_seconds=5,
        ),
    )

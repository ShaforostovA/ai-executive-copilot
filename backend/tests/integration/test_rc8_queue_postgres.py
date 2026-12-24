# ruff: noqa: F811  (pytest fixtures imported from rc8_support)
"""RC8.2 PostgreSQL: schema invariants, quotas, uploads, queue fencing, retention."""

import asyncio
from datetime import date, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from rc8_support import (  # noqa: F401
    QUOTAS,
    alembic,
    create_owner,
    database_url,
    factory,
    job_source,
    new_recording,
    rc8_migrated,
    uploaded_recording,
)
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError

from copilot_api.telegram.models import NotificationOutbox
from copilot_api.transcription.media import MediaInfo
from copilot_api.transcription.minutes import ActionItem, Decision, MeetingMinutes
from copilot_api.transcription.models import (
    MeetingAudioDeletion,
    MeetingMinutesRow,
    MeetingRecording,
    MinutesItem,
    MinutesItemSource,
    TranscriptionJob,
    TranscriptSegmentRow,
)
from copilot_api.transcription.pipeline import PipelineResult
from copilot_api.transcription.provider import Transcript, TranscriptSegment
from copilot_api.transcription.queue import backoff_seconds, run_maintenance
from copilot_api.transcription.repository import MeetingError, MeetingRepository, Quotas
from copilot_api.transcription.runtime import build_pipeline
from copilot_api.transcription.schemas import ProcessingStage
from copilot_api.transcription.settings import TranscriptionSettings
from copilot_api.transcription.storage import AudioStorage
from copilot_api.transcription.worker import JobOutcome, TranscriptionWorker

pytestmark = pytest.mark.asyncio


def result(*texts: str, decision: str | None = None, action: str | None = None) -> PipelineResult:
    segments = tuple(
        TranscriptSegment(i * 3000, i * 3000 + 2500, t, "S1" if i % 2 == 0 else "S2")
        for i, t in enumerate(texts)
    )
    minutes = MeetingMinutes(
        summary="Синтетическая сводка",
        decisions=[Decision(text=decision, source_segments=[0])] if decision else [],
        action_items=[
            ActionItem(text=action, assignee="Мария", due_text="до 15.12", source_segments=[1])
        ]
        if action
        else [],
    )
    return PipelineResult(
        transcript=Transcript("ru", len(texts) * 3000, segments, "mock", "mock-tone"),
        minutes=minutes,
        media=MediaInfo(len(texts) * 3.0, "pcm_s16le", 8000, 1, False),
        chunks=1,
        warnings=(),
        timings_ms={},
    )


@pytest.fixture
def storage(tmp_path: Path) -> AudioStorage:
    store = AudioStorage(tmp_path / "store", min_free_percent=0)
    store.ensure_layout()
    return store


async def expire_lease(factory, job_id: str) -> None:  # noqa: ANN001
    async with factory() as session, session.begin():
        await session.execute(
            update(TranscriptionJob)
            .where(TranscriptionJob.id == UUID(job_id))
            .values(lease_until=func.now() - timedelta(seconds=1))
        )


async def job_row(factory, recording_id: UUID) -> TranscriptionJob:  # noqa: ANN001
    async with factory() as session:
        return await session.scalar(
            select(TranscriptionJob)
            .where(TranscriptionJob.recording_id == recording_id)
            .order_by(TranscriptionJob.created_at.desc())
        )


async def recording_row(factory, recording_id: UUID) -> MeetingRecording | None:  # noqa: ANN001
    async with factory() as session:
        return await session.get(MeetingRecording, recording_id)


# --- migration -----------------------------------------------------------------------------------


async def test_rc3_to_rc4_rc5_to_rc8_upgrade_and_rollback_keep_existing_data(
    rc8_migrated: str,
    factory,  # noqa: ANN001
) -> None:
    principal, _ = await create_owner(factory)  # RC1–RC3 tables: organizations, users
    alembic(rc8_migrated, "downgrade", "20261126_0002")  # RC3 schema, data kept
    async with factory() as session:
        tables = set(
            await session.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        )
        assert "meeting_recordings" not in tables and "calendar_events" not in tables
        assert await session.scalar(text("SELECT count(*) FROM users")) == 1
    alembic(rc8_migrated, "upgrade", "20261210_0004")  # RC4 + RC5 merged head
    alembic(rc8_migrated, "upgrade", "head")  # RC8 + RC6 persistence
    async with factory() as session:
        assert await session.scalar(text("SELECT version_num FROM alembic_version")) == (
            "lite_20261223_01"
        )
        assert await session.scalar(text("SELECT count(*) FROM semantic_index_jobs")) == 0
        assert await session.scalar(text("SELECT count(*) FROM assistant_conversations")) == 0
        assert (
            await session.scalar(
                text("SELECT count(*) FROM users WHERE id = :id"), {"id": principal.user_id}
            )
            == 1
        )
    alembic(rc8_migrated, "downgrade", "20261210_0004")  # rollback to RC4 + RC5 only
    async with factory() as session:
        tables = set(
            await session.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public'")
            )
        )
        assert (
            not {
                "meeting_recordings",
                "transcription_jobs",
                "minutes_items",
                "semantic_index_jobs",
                "assistant_conversations",
            }
            & tables
        )
        assert {"calendar_events", "telegram_links", "users"} <= tables
    alembic(rc8_migrated, "upgrade", "head")


async def test_orm_models_match_the_migration(factory) -> None:  # noqa: ANN001
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from copilot_api.infrastructure.database.base import Base
    from copilot_api.transcription import models

    rc8 = {
        table.name
        for table in Base.metadata.sorted_tables
        if table.name in models.Base.metadata.tables
        and table.name.startswith(
            ("meeting_", "recording_", "transcription_", "transcript_", "minutes_")
        )
    }
    assert len(rc8) == 9

    def diff(connection):  # noqa: ANN001, ANN202
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        return compare_metadata(context, Base.metadata)

    def touches(change: object) -> bool:
        flat = change if isinstance(change, list) else [change]
        for entry in flat:
            for part in entry[1:]:
                table = getattr(part, "table", None)
                name = table.name if table is not None else part
                if isinstance(name, str) and name in rc8:
                    return True
        return False

    async with factory() as session:
        connection = await session.connection()
        changes = await connection.run_sync(diff)
    assert [c for c in changes if touches(c)] == []


# --- database-level tenant consistency -------------------------------------------------------------


async def test_child_rows_cannot_belong_to_another_owner(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, alice = await create_owner(factory, "alice@example.test")
    _, bob = await create_owner(factory, "bob@example.test")
    recording = await uploaded_recording(factory, alice, storage, tmp_path)
    async with factory() as session:
        session.add(
            TranscriptSegmentRow(
                recording_id=recording.id,
                organization_id=bob.organization_id,  # wrong owner
                owner_id=bob.owner_id,
                idx=0,
                start_ms=0,
                end_ms=10,
                text="x",
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_minutes_cannot_cite_segments_of_another_meeting(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, alice = await create_owner(factory)
    first = await uploaded_recording(factory, alice, storage, tmp_path)
    second = await uploaded_recording(factory, alice, storage, tmp_path)
    async with factory() as session, session.begin():
        segment = TranscriptSegmentRow(
            recording_id=second.id,
            organization_id=alice.organization_id,
            owner_id=alice.owner_id,
            idx=0,
            start_ms=0,
            end_ms=10,
            text="чужая встреча",
        )
        item = MinutesItem(
            recording_id=first.id,
            organization_id=alice.organization_id,
            owner_id=alice.owner_id,
            kind="decision",
            position=0,
            text="решение",
        )
        session.add_all([segment, item])
    async with factory() as session:
        session.add(
            MinutesItemSource(item_id=item.id, segment_id=segment.id, recording_id=first.id)
        )
        with pytest.raises(IntegrityError):
            await session.commit()
    async with factory() as session:
        session.add(
            MinutesItemSource(item_id=item.id, segment_id=segment.id, recording_id=second.id)
        )
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_only_one_active_job_per_recording(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    async with factory() as session:
        session.add(
            TranscriptionJob(
                recording_id=recording.id,
                organization_id=owner.organization_id,
                owner_id=owner.owner_id,
                kind="transcribe",
                status="QUEUED",
                attempts=0,
                max_attempts=3,
                lease_generation=0,
                cancel_requested=False,
            )
        )
        with pytest.raises(IntegrityError):
            await session.commit()


# --- quotas and uploads ------------------------------------------------------------------------------


async def test_concurrent_creates_reserve_slots_and_bytes_atomically(factory) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)

    async def create(size: int, quotas: Quotas):  # noqa: ANN202
        async with factory() as session:
            try:
                return await MeetingRepository(session).create_recording(
                    owner, new_recording(size), quotas
                )
            except MeetingError as error:
                return error.code

    slots = Quotas(max_active=2, owner_quota_bytes=10**9, creates_per_hour=100)
    outcomes = await asyncio.gather(*(create(1000, slots) for _ in range(8)))
    assert sum(not isinstance(o, str) for o in outcomes) == 2
    assert {o for o in outcomes if isinstance(o, str)} == {"active_limit"}

    _, other = await create_owner(factory, "other@example.test")
    owner = other
    bytes_quota = Quotas(max_active=50, owner_quota_bytes=5000, creates_per_hour=100)
    outcomes = await asyncio.gather(*(create(2000, bytes_quota) for _ in range(6)))
    assert sum(not isinstance(o, str) for o in outcomes) == 2  # 2 × 2000 ≤ 5000 < 3 × 2000
    assert {o for o in outcomes if isinstance(o, str)} == {"quota_exceeded"}


async def test_concurrent_uploads_of_one_recording_get_one_slot(factory) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    async with factory() as session:
        recording = await MeetingRepository(session).create_recording(
            owner, new_recording(), QUOTAS
        )

    async def begin():  # noqa: ANN202
        async with factory() as session:
            try:
                token, _ = await MeetingRepository(session).begin_upload(
                    owner, recording.id, timedelta(minutes=30)
                )
                return token
            except MeetingError as error:
                return error.code

    outcomes = await asyncio.gather(*(begin() for _ in range(5)))
    tokens = [o for o in outcomes if isinstance(o, UUID)]
    assert len(tokens) == 1 and set(outcomes) - set(tokens) == {"upload_in_progress"}
    async with factory() as session:
        repository = MeetingRepository(session)
        stale = await repository.finish_upload(
            owner, recording.id, uuid4(), size_bytes=1000, audio_format="wav", max_attempts=3
        )
        assert stale is None  # wrong fencing token
        assert await repository.finish_upload(
            owner, recording.id, tokens[0], size_bytes=1000, audio_format="wav", max_attempts=3
        )
        again = await repository.finish_upload(
            owner, recording.id, tokens[0], size_bytes=1000, audio_format="wav", max_attempts=3
        )
        assert again is None  # no double job
    async with factory() as session:
        jobs = await session.scalar(
            select(func.count()).where(TranscriptionJob.recording_id == recording.id)
        )
    assert jobs == 1


# --- queue: claims and fencing -----------------------------------------------------------------------


async def test_concurrent_claims_lease_a_job_exactly_once(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    for _ in range(3):
        await uploaded_recording(factory, owner, storage, tmp_path, seconds=1)
    sources = [job_source(factory, storage, f"worker-{i}") for i in range(6)]
    claims = await asyncio.gather(*(s.claim() for s in sources))
    claimed_jobs = [c for c in claims if c is not None]
    claimed = [c.spec.job_id for c in claimed_jobs]
    assert len(claimed) == 3 and len(set(claimed)) == 3
    assert all(
        c.spec.organization_id == owner.organization_id and c.spec.owner_id == owner.owner_id
        for c in claimed_jobs
    )


async def test_expired_lease_cannot_be_extended_or_published(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    old = job_source(factory, storage, "worker-a")
    first = await old.claim()
    assert first is not None
    await expire_lease(factory, first.spec.job_id)
    assert await old.cancel_requested(first.spec.job_id) is True  # heartbeat refused
    await old.progress(first.spec.job_id, ProcessingStage.TRANSCRIBING, 50)
    assert (await recording_row(factory, recording.id)).progress_percent == 0
    await old.complete(first.spec.job_id, result("а", "б"))
    assert (await recording_row(factory, recording.id)).status == "PROCESSING"


async def test_same_worker_reclaim_gets_a_new_token_and_late_complete_is_dropped(
    factory,
    storage,
    tmp_path,  # noqa: ANN001
) -> None:
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    stale = job_source(factory, storage, "worker-a")
    first = await stale.claim()
    await expire_lease(factory, first.spec.job_id)
    fresh = job_source(factory, storage, "worker-a")  # same worker id, new process state
    second = await fresh.claim()
    assert second is not None and second.spec.job_id == first.spec.job_id
    assert second.attempts == 1
    job = await job_row(factory, recording.id)
    assert job.lease_generation == 2 and job.attempts == 2
    await stale.complete(first.spec.job_id, result("старый результат"))  # late, old token
    assert (await recording_row(factory, recording.id)).status == "PROCESSING"
    await fresh.complete(second.spec.job_id, result("новый результат"))
    done = await recording_row(factory, recording.id)
    assert done.status == "READY" and done.transcript_revision == 1
    async with factory() as session:
        texts = list(
            await session.scalars(
                select(TranscriptSegmentRow.text).where(
                    TranscriptSegmentRow.recording_id == recording.id
                )
            )
        )
    assert texts == ["новый результат"]


async def test_cancel_racing_with_complete_never_publishes(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    source = job_source(factory, storage)
    claimed = await source.claim()

    async def cancel():  # noqa: ANN202
        async with factory() as session:
            return await MeetingRepository(session).request_cancel(
                owner, recording.id, timedelta(hours=1)
            )

    await asyncio.gather(cancel(), source.complete(claimed.spec.job_id, result("а")))
    row = await recording_row(factory, recording.id)
    job = await job_row(factory, recording.id)
    # Either order is consistent: READY + SUCCEEDED, or CANCELLED + CANCELLED; never a mix.
    assert (row.status, job.status) in {("READY", "SUCCEEDED"), ("CANCELLED", "CANCELLED")}
    async with factory() as session:
        segments = await session.scalar(
            select(func.count()).where(TranscriptSegmentRow.recording_id == recording.id)
        )
    assert (segments > 0) == (row.status == "READY")

    # Deterministic order: cancel strictly before complete → nothing is published.
    second = await uploaded_recording(factory, owner, storage, tmp_path)
    claimed = await source.claim()
    async with factory() as session:
        await MeetingRepository(session).request_cancel(owner, second.id, timedelta(hours=1))
    assert await source.cancel_requested(claimed.spec.job_id) is True
    await source.complete(claimed.spec.job_id, result("не публикуется"))
    row = await recording_row(factory, second.id)
    job = await job_row(factory, second.id)
    assert (row.status, job.status, row.transcript_revision) == ("CANCELLED", "CANCELLED", 0)


async def test_delete_during_processing_stops_the_worker_and_removes_everything(
    factory,
    storage,
    tmp_path,  # noqa: ANN001
) -> None:
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    source = job_source(factory, storage)
    claimed = await source.claim()
    async with factory() as session:
        key = await MeetingRepository(session).delete(owner, recording.id)
    assert key is not None and storage.delete(*key)
    assert await source.cancel_requested(claimed.spec.job_id) is True
    await source.complete(claimed.spec.job_id, result("после удаления"))
    async with factory() as session:
        for model in (MeetingRecording, TranscriptionJob, TranscriptSegmentRow):
            assert await session.scalar(select(func.count()).select_from(model)) == 0
        assert await session.scalar(select(func.count()).select_from(MeetingAudioDeletion)) == 1
    assert not storage.audio_path(owner.organization_id, recording.storage_key).exists()


async def test_exhausted_attempts_after_crashes_fail_the_job(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    for attempt in range(3):
        claimed = await job_source(factory, storage, f"crashing-{attempt}").claim()
        assert claimed is not None
        await expire_lease(factory, claimed.spec.job_id)  # the worker died (OOM, SIGKILL)
    assert await job_source(factory, storage, "next").claim() is None
    job = await job_row(factory, recording.id)
    row = await recording_row(factory, recording.id)
    assert (job.status, job.error_code) == ("FAILED", "worker_crashed")
    assert (row.status, row.error_code) == ("FAILED", "worker_crashed")
    assert row.audio_delete_after is not None  # kept for a manual retry, then deleted


async def test_retry_backoff_and_shutdown_do_not_burn_attempts(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    source = job_source(factory, storage)
    claimed = await source.claim()
    await source.fail(claimed.spec.job_id, JobOutcome.RETRY, "worker_shutdown")
    job = await job_row(factory, recording.id)
    assert (job.status, job.attempts) == ("RETRY", 0)
    claimed = await source.claim()
    await source.fail(claimed.spec.job_id, JobOutcome.RETRY, "engine_unavailable")
    job = await job_row(factory, recording.id)
    assert (job.status, job.attempts, job.error_code) == ("RETRY", 1, "engine_unavailable")
    assert await source.claim() is None  # next_attempt_at is in the future
    assert (await recording_row(factory, recording.id)).status == "UPLOADED"
    assert 0.8 <= backoff_seconds(1, 1, 5) <= 1.2 and backoff_seconds(10, 30, 60) <= 72


async def test_consent_for_another_processor_blocks_the_job(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    assert await job_source(factory, storage, provider="faster_whisper").claim() is None
    row = await recording_row(factory, recording.id)
    assert (row.status, row.error_code) == ("FAILED", "consent_mismatch")


# --- results, re-transcription and user work --------------------------------------------------------


async def test_retranscription_keeps_user_work_and_invalidates_old_citations(
    factory,
    storage,
    tmp_path,  # noqa: ANN001
) -> None:
    _, owner = await create_owner(factory)
    recording = await uploaded_recording(
        factory, owner, storage, tmp_path, meeting_at=None, meeting_timezone=None
    )
    source = job_source(factory, storage)
    claimed = await source.claim()
    await source.complete(
        claimed.spec.job_id,
        result(
            "Решили утвердить бюджет.",
            "Мария, подготовь отчет до 15.12.",
            decision="Утвердить бюджет",
            action="Подготовить отчет",
        ),
    )
    async with factory() as session:
        repository = MeetingRepository(session)
        bundle = await repository.minutes(owner, recording.id)
        decision = next(i for i in bundle.items if i.kind == "decision")
        action = next(i for i in bundle.items if i.kind == "action_item")
        assert decision.origin == "ai" and decision.review_status == "proposed"
        assert bundle.sources[decision.id]
        await repository.review_item(owner, recording.id, action.id, "confirmed")
        old_segments = {s.id for s in await repository.segments(owner, recording.id)}
        edited = await repository.edit_segment(
            owner, recording.id, next(iter(old_segments)), "Исправленный текст"
        )
        assert edited.id in old_segments and edited.original_text is not None
        await repository.enqueue_again(owner, recording.id, allowed=("READY",), max_attempts=3)
    claimed = await source.claim()
    await source.complete(
        claimed.spec.job_id,
        result("Решили утвердить бюджет.", "Другая фраза.", decision="Утвердить бюджет"),
    )
    async with factory() as session:
        repository = MeetingRepository(session)
        bundle = await repository.minutes(owner, recording.id)
        new_segments = {s.id for s in await repository.segments(owner, recording.id)}
        assert not new_segments & old_segments  # full re-transcription: new UUIDs
        by_id = {i.id: i for i in bundle.items}
        assert decision.id in by_id  # untouched AI item, same text → same item_id
        kept = by_id[action.id]  # the owner's confirmed item survives …
        assert kept.review_status == "confirmed" and kept.needs_review
        assert bundle.sources[action.id] == []  # … without stale citations
        row = await session.get(MeetingRecording, recording.id)
        assert row.transcript_revision == 2
        minutes = await session.get(MeetingMinutesRow, recording.id)
        assert minutes.transcript_revision == 2


async def test_audio_retention_policies_and_maintenance(factory, storage, tmp_path) -> None:  # noqa: ANN001
    _, owner = await create_owner(factory)
    immediate = await uploaded_recording(
        factory,
        owner,
        storage,
        tmp_path,
        retention_policy="delete_after_processing",
        retention_hours=0,
    )
    kept = await uploaded_recording(factory, owner, storage, tmp_path)
    source = job_source(factory, storage)
    for _ in range(2):
        claimed = await source.claim()
        await source.complete(claimed.spec.job_id, result("текст"))
    assert (await recording_row(factory, immediate.id)).audio_status == "deleted"
    assert not storage.audio_path(owner.organization_id, immediate.storage_key).exists()
    row = await recording_row(factory, kept.id)
    assert row.audio_status == "present" and row.audio_delete_after is not None
    async with factory() as session, session.begin():
        await session.execute(
            update(MeetingRecording)
            .where(MeetingRecording.id == kept.id)
            .values(audio_delete_after=func.now() - timedelta(seconds=1))
        )
    orphan = storage.audio_path(owner.organization_id, uuid4())
    orphan.write_bytes(b"crash between write and commit")
    import os

    os.utime(orphan, (1, 1))
    async with factory() as session:
        abandoned = await MeetingRepository(session).create_recording(
            owner, new_recording(), QUOTAS
        )
    async with factory() as session, session.begin():
        await session.execute(
            update(MeetingRecording)
            .where(MeetingRecording.id == abandoned.id)
            .values(created_at=func.now() - timedelta(days=2))
        )
    report = await run_maintenance(
        factory, storage, upload_abandon=timedelta(hours=24), orphan_age=timedelta(minutes=1)
    )
    assert (report.audio_expired, report.abandoned_uploads, report.orphan_files) == (1, 1, 1)
    assert (await recording_row(factory, kept.id)).audio_status == "deleted"
    assert await recording_row(factory, abandoned.id) is None
    assert not orphan.exists()


async def test_meeting_date_uses_the_given_zone_only(factory, storage, tmp_path) -> None:  # noqa: ANN001
    from datetime import UTC, datetime

    _, owner = await create_owner(factory)
    late_evening = datetime(2026, 12, 14, 20, 30, tzinfo=UTC)  # 15.12 01:30 in UTC+05:00
    await uploaded_recording(
        factory, owner, storage, tmp_path, meeting_at=late_evening, meeting_timezone="+05:00"
    )
    claimed = await job_source(factory, storage).claim()
    assert claimed.spec.meeting_date == date(2026, 12, 15)
    await uploaded_recording(factory, owner, storage, tmp_path, meeting_at=late_evening)
    claimed = await job_source(factory, storage, "worker-b").claim()
    assert claimed.spec.meeting_date is None  # no zone → no date is invented


async def test_ready_meeting_enqueues_protocol_notification(factory, tmp_path) -> None:  # noqa: ANN001
    principal, meeting_owner = await create_owner(factory)
    storage = AudioStorage(tmp_path / "store", min_free_percent=0)
    uploaded = await uploaded_recording(factory, meeting_owner, storage, tmp_path, seconds=10.0)
    settings = TranscriptionSettings(
        _env_file=None,
        provider="mock",
        storage_dir=storage.root,
        work_dir=tmp_path / "work",
        storage_min_free_percent=0,
        isolation="inprocess",
    )
    worker = TranscriptionWorker(
        job_source(factory, storage),
        build_pipeline(settings, settings.work_dir),
    )
    assert await worker.run_once() is JobOutcome.READY
    async with factory() as session:
        notification = await session.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.organization_id == principal.organization_id,
                NotificationOutbox.owner_id == principal.user_id,
                NotificationOutbox.category == "MEETING_READY",
            )
        )
        assert notification is not None
        assert notification.payload["recording_id"] == str(uploaded.id)


async def test_gigachat_minutes_use_shared_owner_ai_budget(factory) -> None:  # noqa: ANN001
    from copilot_api.infrastructure.database.models import AIRequest
    from copilot_api.transcription.gigachat_minutes import MinutesBudgetError, owner_budget

    _, owner = await create_owner(factory)
    consume = owner_budget(
        factory,
        owner.organization_id,
        owner.owner_id,
        per_minute_limit=1,
        daily_limit=1,
    )
    await consume()
    with pytest.raises(MinutesBudgetError):
        await consume()
    async with factory() as session:
        count = await session.scalar(
            select(func.count())
            .select_from(AIRequest)
            .where(
                AIRequest.organization_id == owner.organization_id,
                AIRequest.owner_id == owner.owner_id,
            )
        )
    assert count == 1


async def test_ready_transcript_indexed_after_minutes_failure(factory, storage, tmp_path) -> None:
    from dataclasses import replace

    from copilot_api.infrastructure.semantic.hooks import SemanticIndexHooks
    from copilot_api.infrastructure.semantic.meetings import PostgresMeetingSemanticSourceRepository

    _, owner = await create_owner(factory)
    recording = await uploaded_recording(factory, owner, storage, tmp_path)
    source = job_source(factory, storage)
    source.hooks = SemanticIndexHooks()
    claimed = await source.claim()
    await source.complete(
        claimed.spec.job_id,
        replace(result("Текст сохранён"), minutes=None, warnings=("minutes_failed",)),
    )
    async with factory() as session:
        assert (await session.get(MeetingRecording, recording.id)).status == "READY"
        assert (
            await session.scalar(
                text("select count(*) from semantic_index_jobs where source_id = :id"),
                {"id": str(recording.id)},
            )
            == 1
        )
        (snapshot,) = await PostgresMeetingSemanticSourceRepository(session).get_sources(
            owner.organization_id, owner.owner_id, {recording.id}
        )
        assert snapshot.source.content == "Текст сохранён"
        assert [doc.source_type for doc in snapshot.documents] == ["transcript_segment"]


async def test_paused_recording_keeps_its_queue_slot(factory, storage, tmp_path, monkeypatch):  # noqa: ANN001
    from dataclasses import replace

    from copilot_api.core.config import Settings
    from copilot_api.infrastructure.database.models import SystemPolicy, User
    from copilot_api.services import control

    _, owner = await create_owner(factory)
    await uploaded_recording(factory, owner, storage, tmp_path, seconds=1)
    source = job_source(factory, storage)
    core = Settings(
        _env_file=None,
        environment="test",
        deployment_profile="full",
        module_limits={"speech": {"cpu": 5, "ram": 64, "disk": 256}},
    )
    source.config = replace(source.config, policy_settings=core)
    monkeypatch.setenv("COPILOT_TRANSCRIPTION_PROVIDER", "mock")
    monkeypatch.setattr(
        control,
        "sample",
        lambda _: {
            "memory": 8192,
            "available": 4000,
            "disk_free": 10000,
            "cpus": 4,
            "average": 5,
            "peak": 10,
            "paused_until": 0,
        },
    )
    async with factory() as db:
        policy = await db.get(SystemPolicy, 1)
        old = policy.config
        policy.config = {}
        await db.commit()
        try:
            assert await source.claim() is None
            policy.config = {"enabled": ["speech"], "stt": "mock"}
            u = await db.get(User, owner.owner_id)
            u.preferences = {"paused": ["speech"]}
            await db.commit()
            assert await source.claim() is None
            u.preferences = {}
            await db.commit()
            assert await source.claim() is not None
        finally:
            policy.config = old
            await db.commit()

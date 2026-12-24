"""PostgreSQL job queue for the transcription worker (RC8.2).

Claiming uses `FOR UPDATE SKIP LOCKED`. Every claim gets a fresh **lease token** and bumps
`lease_generation` (fencing): heartbeat, progress, complete and fail all require

    id = :job AND lease_owner = :worker AND lease_token = :token
    AND status = 'LEASED' AND lease_until > now()        -- database time, not the worker's

and `complete` additionally requires `cancel_requested = false` and a live recording. A worker
whose lease expired therefore cannot extend it, cannot publish progress and cannot save a
result, even if it reuses its worker id and even if it later gets the same job again (the old
token is dead). Lost lease → the heartbeat returns "cancel" and the worker kills its job.

Recovery: an expired lease is claimable again (attempts + 1). Expired leases whose job was
cancelled are finalized as CANCELLED; those that used all attempts as FAILED `worker_crashed`.
"""

import logging
import random
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.notifications.categories import NotificationCategory
from copilot_api.notifications.outbox import enqueue
from copilot_api.notifications.settings_service import (
    NotificationSettingsService,
    category_allowed,
)
from copilot_api.transcription.indexing import NOOP_HOOKS, SemanticIndexHooks
from copilot_api.transcription.models import (
    ACTIVE_JOB_STATUSES,
    ERROR_CODES,
    MeetingAudioDeletion,
    MeetingRecording,
    RecordingConsent,
    TranscriptionJob,
)
from copilot_api.transcription.pipeline import JobSpec, PipelineResult
from copilot_api.transcription.repository import (
    meeting_date,
    replace_transcript,
    write_minutes,
)
from copilot_api.transcription.schemas import ProcessingStage
from copilot_api.transcription.storage import AudioStorage
from copilot_api.transcription.worker import ClaimedJob, JobOutcome

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class QueueConfig:
    worker_id: str
    provider: str
    lease_seconds: int = 120
    retry_base_seconds: int = 30
    retry_max_seconds: int = 1800
    failed_audio_retention_hours: int = 72
    playback_retention_hours: int = 72
    policy_settings: object | None = None


@dataclass
class _Lease:
    token: UUID
    recording_id: UUID


def _fence(job_id: UUID, worker: str, token: UUID):  # noqa: ANN202 - SQL expression
    return and_(
        TranscriptionJob.id == job_id,
        TranscriptionJob.lease_owner == worker,
        TranscriptionJob.lease_token == token,
        TranscriptionJob.status == "LEASED",
        TranscriptionJob.lease_until > func.now(),
    )


def backoff_seconds(attempts: int, base: int, cap: int, rng: random.Random | None = None) -> float:
    """min(cap, base · 2^(attempts−1)) · U(0.8, 1.2) — exponential with jitter."""
    rng = rng or random.Random()  # noqa: S311 - jitter, not security
    raw = min(cap, base * 2 ** max(0, attempts - 1))
    return raw * rng.uniform(0.8, 1.2)


def retention_deadline(recording: MeetingRecording, now: datetime) -> datetime:
    if recording.retention_policy == "delete_after_processing":
        return now
    return now + timedelta(hours=recording.retention_hours)


class PostgresJobSource:
    def __init__(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        storage: AudioStorage,
        config: QueueConfig,
        hooks: SemanticIndexHooks = NOOP_HOOKS,
    ) -> None:
        self.session_factory = session_factory
        self.storage = storage
        self.config = config
        self.hooks = hooks
        self._leases: dict[str, _Lease] = {}

    # --- claim -----------------------------------------------------------------------------

    async def reap_expired(self) -> int:
        """Finalize expired leases that must not run again (cancelled / out of attempts).

        Lock order everywhere is recording → job (as in the API), so this never deadlocks
        with a concurrent cancel or delete; a recording locked right now is simply skipped.
        """
        now = datetime.now(UTC)
        hold = now + timedelta(hours=self.config.failed_audio_retention_hours)
        async with self.session_factory() as session, session.begin():
            expired = (
                await session.execute(
                    select(
                        TranscriptionJob.recording_id,
                        TranscriptionJob.cancel_requested,
                    ).where(
                        TranscriptionJob.status == "LEASED",
                        TranscriptionJob.lease_until < func.now(),
                        TranscriptionJob.cancel_requested.is_(True)
                        | (TranscriptionJob.attempts >= TranscriptionJob.max_attempts),
                    )
                )
            ).all()
            if not expired:
                return 0
            locked = set(
                await session.scalars(
                    select(MeetingRecording.id)
                    .where(MeetingRecording.id.in_([r for r, _ in expired]))
                    .with_for_update(skip_locked=True)
                )
            )
            done = 0
            for recording_id, cancelled in expired:
                if recording_id not in locked:
                    continue
                job_values = (
                    _released(status="CANCELLED")
                    if cancelled
                    else _released(status="FAILED", error_code="worker_crashed")
                )
                result = await session.execute(
                    update(TranscriptionJob)
                    .where(
                        TranscriptionJob.recording_id == recording_id,
                        TranscriptionJob.status == "LEASED",
                        TranscriptionJob.lease_until < func.now(),
                    )
                    .values(job_values)
                )
                if not result.rowcount:
                    continue
                await session.execute(
                    update(MeetingRecording)
                    .where(MeetingRecording.id == recording_id)
                    .values(
                        status="CANCELLED" if cancelled else "FAILED",
                        error_code=None if cancelled else "worker_crashed",
                        audio_delete_after=hold,
                    )
                )
                done += 1
        return done

    async def claim(self) -> ClaimedJob | None:
        await self.reap_expired()
        for _ in range(5):  # skip jobs that turn out to be unrunnable (consent, missing file)
            claimed, retry = await self._claim_one()
            if claimed is not None or not retry:
                return claimed
        return None

    async def _claim_one(self) -> tuple[ClaimedJob | None, bool]:
        token = uuid4()
        async with self.session_factory() as session, session.begin():
            eligibility = []
            core = self.config.policy_settings
            if core is not None and core.deployment_profile != "legacy":
                from copilot_api.services.control import (
                    SystemPolicy,
                    User,
                    active,
                    admission,
                    dependencies,
                    sample,
                )

                cfg = (await session.get(SystemPolicy, 1)).config
                if not active("speech", cfg, {"consent": True}, core):
                    return None, False
                verdict, _ = admission(core, sample(core), "speech", cfg.get("enabled", []))
                if verdict != "ALLOWED":
                    return None, False
                deps = dependencies("speech", cfg)
                owners = select(User.id).where(User.is_active)
                for key in ["speech", *deps]:
                    owners = owners.where(~User.preferences.contains({"paused": [key]}))
                if "external" in deps:
                    owners = owners.where(User.preferences.contains({"consent": True}))
                eligibility.append(
                    TranscriptionJob.recording_id.in_(
                        select(MeetingRecording.id).where(MeetingRecording.owner_id.in_(owners))
                    )
                )
            candidate = await session.scalar(
                select(TranscriptionJob.id)
                .where(*eligibility)
                .where(
                    (
                        TranscriptionJob.status.in_(("QUEUED", "RETRY"))
                        & (TranscriptionJob.next_attempt_at <= func.now())
                    )
                    | (
                        (TranscriptionJob.status == "LEASED")
                        & (TranscriptionJob.lease_until < func.now())
                    ),
                    TranscriptionJob.cancel_requested.is_(False),
                )
                .order_by(TranscriptionJob.next_attempt_at, TranscriptionJob.created_at)
                .limit(1)
                .with_for_update(skip_locked=True)
            )
            if candidate is None:
                return None, False
            recording_id = await session.scalar(
                select(TranscriptionJob.recording_id).where(TranscriptionJob.id == candidate)
            )
            recording = await session.scalar(
                select(MeetingRecording)
                .where(MeetingRecording.id == recording_id)
                .with_for_update(skip_locked=True)
            )
            if recording is None:  # being cancelled/deleted right now; try again later
                return None, False
            job = await session.scalar(
                update(TranscriptionJob)
                .where(TranscriptionJob.id == candidate)
                .values(
                    status="LEASED",
                    attempts=TranscriptionJob.attempts + 1,
                    lease_owner=self.config.worker_id,
                    lease_token=token,
                    lease_generation=TranscriptionJob.lease_generation + 1,
                    lease_until=func.now() + timedelta(seconds=self.config.lease_seconds),
                    heartbeat_at=func.now(),
                    updated_at=func.now(),
                )
                .returning(TranscriptionJob)
            )
            assert job is not None
            consent = await session.scalar(
                select(RecordingConsent).where(RecordingConsent.recording_id == recording.id)
            )
            problem = None
            if (
                consent is None
                or consent.provider != self.config.provider
                or (self.config.provider == "speechkit" and not consent.audio_leaves_infrastructure)
            ):
                # Audio must never go to a processor the owner did not agree to.
                problem = "consent_mismatch"
            elif (
                recording.audio_status != "present"
                or not self.storage.audio_path(
                    recording.organization_id, recording.storage_key
                ).is_file()
            ):
                problem = "audio_missing"
            if problem is not None:
                job.status = "FAILED"
                job.error_code = problem
                job.finished_at = func.now()
                job.lease_owner = job.lease_token = job.lease_until = None
                recording.status = "FAILED"
                recording.error_code = problem
                return None, True
            recording.status = "PROCESSING"
            recording.stage = ProcessingStage.PROBING.value
            recording.progress_percent = 0
            recording.error_code = None
            spec = JobSpec(
                job_id=str(job.id),
                audio_path=self.storage.audio_path(
                    recording.organization_id, recording.storage_key
                ),
                organization_id=recording.organization_id,
                owner_id=recording.owner_id,
                language=recording.language,
                diarize=recording.diarize,
                expected_speakers=recording.expected_speakers,
                meeting_date=meeting_date(recording),
                title=recording.title,
            )
            attempts_before = job.attempts - 1
        self._leases[spec.job_id] = _Lease(token, recording.id)
        return ClaimedJob(spec, attempts_before), True

    # --- fenced updates --------------------------------------------------------------------

    def _lease(self, job_id: str) -> _Lease | None:
        return self._leases.get(job_id)

    async def cancel_requested(self, job_id: str) -> bool:
        """Heartbeat. True = stop now: cancel requested, lease lost or the recording deleted."""
        lease = self._lease(job_id)
        if lease is None:
            return True
        async with self.session_factory() as session, session.begin():
            row = await session.execute(
                update(TranscriptionJob)
                .where(_fence(UUID(job_id), self.config.worker_id, lease.token))
                .values(
                    lease_until=func.now() + timedelta(seconds=self.config.lease_seconds),
                    heartbeat_at=func.now(),
                )
                .returning(TranscriptionJob.cancel_requested)
            )
            flag = row.scalar_one_or_none()
        if flag is None:
            logger.warning("Transcription lease lost; stopping the job")
            return True
        return bool(flag)

    async def progress(self, job_id: str, stage: ProcessingStage, percent: int) -> None:
        lease = self._lease(job_id)
        if lease is None:
            return
        status = "ANALYZING" if stage is ProcessingStage.EXTRACTING_MINUTES else "PROCESSING"
        async with self.session_factory() as session, session.begin():
            fenced = select(TranscriptionJob.id).where(
                _fence(UUID(job_id), self.config.worker_id, lease.token)
            )
            await session.execute(
                update(MeetingRecording)
                .where(MeetingRecording.id == lease.recording_id, fenced.exists())
                .values(
                    stage=stage.value,
                    progress_percent=max(0, min(100, percent)),
                    status=status,
                )
            )

    async def complete(self, job_id: str, result: PipelineResult) -> None:
        """Save transcript + minutes and set READY in one transaction — or nothing at all."""
        lease = self._leases.pop(job_id, None)
        if lease is None:
            return
        now = datetime.now(UTC)
        delete_now: tuple[UUID, UUID] | None = None
        async with self.session_factory() as session, session.begin():
            recording = await session.scalar(
                select(MeetingRecording)
                .where(
                    MeetingRecording.id == lease.recording_id,
                    MeetingRecording.status.in_(("PROCESSING", "ANALYZING")),
                )
                .with_for_update()
            )
            job = await session.scalar(
                select(TranscriptionJob)
                .where(_fence(UUID(job_id), self.config.worker_id, lease.token))
                .with_for_update()
            )
            if job is None or recording is None:
                logger.warning("Discarding a transcription result: lease lost")
                return
            if job.cancel_requested:  # cancelled while finishing: never publish
                job.status = "CANCELLED"
                job.finished_at = now
                job.lease_owner = job.lease_token = job.lease_until = None
                recording.status = "CANCELLED"
                recording.audio_delete_after = now + timedelta(
                    hours=self.config.failed_audio_retention_hours
                )
                return
            segment_ids = await replace_transcript(session, recording, result.transcript)
            await write_minutes(
                session,
                recording,
                result.minutes,
                segment_ids,
                generated_by=result.minutes_provider if result.minutes is not None else "none",
                warnings=[w for w in result.warnings if w.startswith("minutes_")],
                transcript_replaced=True,
            )
            recording.status = "READY"
            recording.stage = ProcessingStage.DONE.value
            recording.progress_percent = 100
            recording.duration_ms = result.media.duration_ms
            recording.warnings = list(result.warnings)
            recording.transcript_provider = result.transcript.provider
            recording.transcript_model = result.transcript.model[:64]
            recording.error_code = None
            recording.ready_at = now
            recording.audio_delete_after = retention_deadline(recording, now)
            if recording.retention_policy == "delete_after_processing":
                delete_now = (recording.organization_id, recording.storage_key)
            job.status = "SUCCEEDED"
            job.finished_at = now
            job.lease_owner = job.lease_token = job.lease_until = None
            await self.hooks.transcript_ready(
                session, recording.organization_id, recording.owner_id, recording.id
            )
            settings = await NotificationSettingsService(session).get(
                recording.organization_id, recording.owner_id
            )
            if category_allowed(settings, NotificationCategory.MEETING_READY):
                await enqueue(
                    session,
                    recording.organization_id,
                    recording.owner_id,
                    NotificationCategory.MEETING_READY,
                    f"meeting_ready:{recording.id}:{recording.transcript_revision}",
                    {
                        "recording_id": str(recording.id),
                        "title": recording.title,
                    },
                    now,
                )
        if delete_now is not None and self.storage.delete(*delete_now):
            async with self.session_factory() as session, session.begin():
                await session.execute(
                    update(MeetingRecording)
                    .where(
                        MeetingRecording.storage_key == delete_now[1],
                        MeetingRecording.audio_delete_after <= func.now(),
                    )
                    .values(audio_status="deleted", audio_delete_after=None)
                )

    async def fail(self, job_id: str, outcome: JobOutcome, error_code: str) -> None:
        lease = self._leases.pop(job_id, None)
        if lease is None:
            return
        code = error_code if error_code in ERROR_CODES else None
        now = datetime.now(UTC)
        hold = now + timedelta(hours=self.config.failed_audio_retention_hours)
        async with self.session_factory() as session, session.begin():
            recording = await session.scalar(
                select(MeetingRecording)
                .where(MeetingRecording.id == lease.recording_id)
                .with_for_update()
            )
            job = await session.scalar(
                select(TranscriptionJob)
                .where(_fence(UUID(job_id), self.config.worker_id, lease.token))
                .with_for_update()
            )
            if job is None:
                return  # lease lost: whoever holds it now decides
            if job.cancel_requested or outcome is JobOutcome.CANCELLED:
                job.status, recording_status, code = "CANCELLED", "CANCELLED", None
            elif outcome is JobOutcome.RETRY and job.attempts < job.max_attempts:
                attempts = job.attempts
                if error_code == "worker_shutdown":  # a deploy is not the file's fault
                    job.attempts = max(0, job.attempts - 1)
                    delay = 0.0
                else:
                    delay = backoff_seconds(
                        attempts, self.config.retry_base_seconds, self.config.retry_max_seconds
                    )
                job.status = "RETRY"
                job.next_attempt_at = now + timedelta(seconds=delay)
                recording_status = "UPLOADED"
            else:
                job.status, recording_status = "FAILED", "FAILED"
                code = code or "unknown"
            job.error_code = code
            job.lease_owner = job.lease_token = job.lease_until = None
            if job.status != "RETRY":
                job.finished_at = now
            if recording is not None:
                recording.status = recording_status
                recording.stage = ProcessingStage.QUEUED.value
                if recording_status == "UPLOADED":
                    recording.progress_percent = 0
                else:
                    recording.error_code = code
                    recording.audio_delete_after = hold


def _released(**values: object) -> dict[str, object]:
    return {
        **values,
        "lease_owner": None,
        "lease_token": None,
        "lease_until": None,
        "finished_at": func.now(),
        "updated_at": func.now(),
    }


# --- maintenance (retention) ---------------------------------------------------------------


@dataclass
class MaintenanceReport:
    audio_expired: int = 0
    deletions_done: int = 0
    abandoned_uploads: int = 0
    orphan_files: int = 0


async def run_maintenance(
    session_factory: async_sessionmaker[AsyncSession],
    storage: AudioStorage,
    *,
    upload_abandon: timedelta,
    orphan_age: timedelta,
    batch: int = 100,
) -> MaintenanceReport:
    """Idempotent retention pass: expired audio, pending file deletions, abandoned uploads,
    orphan files (crash between file write and commit). Logs counts only."""
    report = MaintenanceReport()
    async with session_factory() as session:
        expired = (
            await session.execute(
                select(MeetingRecording.organization_id, MeetingRecording.storage_key)
                .where(
                    MeetingRecording.audio_status == "present",
                    MeetingRecording.audio_delete_after <= func.now(),
                    ~select(TranscriptionJob.id)
                    .where(
                        TranscriptionJob.recording_id == MeetingRecording.id,
                        TranscriptionJob.status.in_(ACTIVE_JOB_STATUSES),
                    )
                    .exists(),
                )
                .limit(batch)
            )
        ).all()
    for organization_id, storage_key in expired:
        if storage.delete(organization_id, storage_key):
            async with session_factory() as session, session.begin():
                result = await session.execute(
                    update(MeetingRecording)
                    .where(
                        MeetingRecording.storage_key == storage_key,
                        MeetingRecording.audio_delete_after <= func.now(),
                    )
                    .values(audio_status="deleted", audio_delete_after=None)
                )
                report.audio_expired += result.rowcount or 0
    async with session_factory() as session:
        pending = (
            await session.execute(
                select(MeetingAudioDeletion.organization_id, MeetingAudioDeletion.storage_key)
                .where(MeetingAudioDeletion.delete_after <= func.now())
                .limit(batch)
            )
        ).all()
    for organization_id, storage_key in pending:
        if storage.delete(organization_id, storage_key):
            async with session_factory() as session, session.begin():
                await session.execute(
                    delete(MeetingAudioDeletion).where(
                        MeetingAudioDeletion.storage_key == storage_key
                    )
                )
                report.deletions_done += 1
    async with session_factory() as session, session.begin():
        abandoned = await session.execute(
            delete(MeetingRecording)
            .where(
                MeetingRecording.status == "UPLOADING",
                MeetingRecording.created_at < func.now() - upload_abandon,
            )
            .returning(MeetingRecording.id)
        )
        report.abandoned_uploads = len(abandoned.all())
    async with session_factory() as session:
        known = set(
            await session.scalars(
                select(MeetingRecording.storage_key).where(
                    MeetingRecording.audio_status.in_(("pending", "present"))
                )
            )
        ) | set(await session.scalars(select(MeetingAudioDeletion.storage_key)))
    report.orphan_files = storage.sweep(known, orphan_age.total_seconds())
    if any(vars(report).values()):
        logger.info("Transcription maintenance: %s", vars(report))
    return report

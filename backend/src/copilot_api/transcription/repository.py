"""Owner-scoped persistence of meetings (RC8.2).

Every public method takes the owner (`organization_id`, `owner_id`) and puts both into the
WHERE clause; a recording of another owner is indistinguishable from a missing one (404).
Child rows are additionally bound to their recording's owner by composite foreign keys
(`models.py`), so a bug in a query cannot attach data to someone else's meeting.

Semantic indexing (RC6) hooks are called inside the same transactions that change indexable
content (`indexing.py`); this module never talks to Qdrant.
"""

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import Select, and_, delete, func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.transcription.evaluation import normalize_text
from copilot_api.transcription.indexing import NOOP_HOOKS, SemanticIndexHooks
from copilot_api.transcription.minutes import MeetingMinutes
from copilot_api.transcription.models import (
    ACTIVE_JOB_STATUSES,
    MeetingAudioDeletion,
    MeetingMinutesRow,
    MeetingRecording,
    MeetingSpeaker,
    MinutesItem,
    MinutesItemSource,
    RecordingConsent,
    TranscriptionJob,
    TranscriptSegmentRow,
)
from copilot_api.transcription.provider import Transcript

ACTIVE_RECORDING_STATUSES = ("UPLOADING", "UPLOADED", "PROCESSING", "ANALYZING")
FINAL_RECORDING_STATUSES = ("READY", "FAILED", "CANCELLED")


class MeetingError(Exception):
    """Maps to the API error envelope: HTTP status + stable machine code."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


def not_found() -> MeetingError:
    return MeetingError(404, "not_found", "Recording not found.")


@dataclass(frozen=True)
class Owner:
    organization_id: UUID
    owner_id: UUID


@dataclass(frozen=True)
class NewRecording:
    title: str
    file_name: str
    audio_format: str
    size_bytes: int
    language: str
    diarize: bool
    expected_speakers: int | None
    meeting_at: datetime | None
    meeting_timezone: str | None
    retention_policy: str
    retention_hours: int
    provider: str
    consent_text_version: str
    audio_leaves_infrastructure: bool
    processor: str | None


@dataclass(frozen=True)
class Quotas:
    max_active: int
    owner_quota_bytes: int
    creates_per_hour: int


@dataclass
class MinutesBundle:
    minutes: MeetingMinutesRow | None
    items: list[MinutesItem]
    sources: dict[UUID, list[UUID]] = field(default_factory=dict)


def _owned(model: Any, owner: Owner) -> Any:
    return and_(model.organization_id == owner.organization_id, model.owner_id == owner.owner_id)


class MeetingRepository:
    def __init__(self, session: AsyncSession, hooks: SemanticIndexHooks = NOOP_HOOKS) -> None:
        self.session = session
        self.hooks = hooks

    @asynccontextmanager
    async def _tx(self) -> AsyncIterator[None]:
        """One transaction per operation. A read the request already made on this session
        (authentication) is committed first, so `begin()` never nests."""
        if self.session.in_transaction():
            await self.session.commit()
        async with self.session.begin():
            yield

    # --- recordings ------------------------------------------------------------------------

    async def _lock_owner(self, owner: Owner) -> None:
        """Serializes quota checks of one owner across API processes (transaction-scoped)."""
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 8008))"),
            {"key": f"rc8-quota:{owner.organization_id}:{owner.owner_id}"},
        )

    async def create_recording(
        self, owner: Owner, new: NewRecording, quotas: Quotas
    ) -> MeetingRecording:
        """Atomically reserve an upload slot and the declared bytes, then insert the recording
        with its consent. Concurrent creates of one owner are serialized by an advisory lock,
        so two requests cannot both pass a limit that only one fits into."""
        async with self._tx():
            await self._lock_owner(owner)
            active = await self.session.scalar(
                select(func.count())
                .select_from(MeetingRecording)
                .where(_owned(MeetingRecording, owner))
                .where(MeetingRecording.status.in_(ACTIVE_RECORDING_STATUSES))
            )
            if (active or 0) >= quotas.max_active:
                raise MeetingError(
                    409, "active_limit", "Too many recordings are being uploaded or processed."
                )
            stored = await self.session.scalar(
                select(func.coalesce(func.sum(MeetingRecording.size_bytes), 0))
                .where(_owned(MeetingRecording, owner))
                .where(MeetingRecording.audio_status.in_(("pending", "present")))
            )
            if int(stored or 0) + new.size_bytes > quotas.owner_quota_bytes:
                raise MeetingError(507, "quota_exceeded", "The audio storage quota is exhausted.")
            recent = await self.session.scalar(
                select(func.count())
                .select_from(MeetingRecording)
                .where(_owned(MeetingRecording, owner))
                .where(MeetingRecording.created_at > func.now() - timedelta(hours=1))
            )
            if (recent or 0) >= quotas.creates_per_hour:
                raise MeetingError(429, "rate_limit_exceeded", "Too many recordings this hour.")
            recording = MeetingRecording(
                id=uuid4(),
                organization_id=owner.organization_id,
                owner_id=owner.owner_id,
                title=new.title,
                file_name=new.file_name,
                audio_format=new.audio_format,
                size_bytes=new.size_bytes,
                storage_key=uuid4(),
                audio_status="pending",
                retention_policy=new.retention_policy,
                retention_hours=new.retention_hours,
                language=new.language,
                diarize=new.diarize,
                expected_speakers=new.expected_speakers,
                meeting_at=new.meeting_at,
                meeting_timezone=new.meeting_timezone,
                status="UPLOADING",
                stage="QUEUED",
                progress_percent=0,
                provider=new.provider,
                transcript_revision=0,
                warnings=[],
            )
            self.session.add(recording)
            await self.session.flush()
            self.session.add(
                RecordingConsent(
                    recording_id=recording.id,
                    organization_id=owner.organization_id,
                    owner_id=owner.owner_id,
                    consent_text_version=new.consent_text_version,
                    provider=new.provider,
                    audio_leaves_infrastructure=new.audio_leaves_infrastructure,
                    processor=new.processor,
                    retention_policy=new.retention_policy,
                    retention_hours=new.retention_hours,
                )
            )
        await self.session.refresh(recording)
        return recording

    def _recording(self, owner: Owner, recording_id: UUID) -> Select[tuple[MeetingRecording]]:
        return select(MeetingRecording).where(
            MeetingRecording.id == recording_id, _owned(MeetingRecording, owner)
        )

    async def get(self, owner: Owner, recording_id: UUID) -> MeetingRecording:
        recording = await self.session.scalar(self._recording(owner, recording_id))
        if recording is None:
            raise not_found()
        return recording

    async def list_recordings(
        self, owner: Owner, limit: int, before: tuple[datetime, UUID] | None = None
    ) -> list[MeetingRecording]:
        query = self._recording_list(owner)
        if before is not None:
            created_at, recording_id = before
            query = query.where(
                (MeetingRecording.created_at < created_at)
                | (
                    (MeetingRecording.created_at == created_at)
                    & (MeetingRecording.id < recording_id)
                )
            )
        rows = await self.session.scalars(query.limit(limit))
        return list(rows)

    async def list_action_items(
        self, owner: Owner, limit: int
    ) -> list[tuple[MinutesItem, str, str | None]]:
        query = (
            select(MinutesItem, MeetingRecording.title, MeetingRecording.transcript_provider)
            .join(MeetingRecording, MeetingRecording.id == MinutesItem.recording_id)
            .where(
                _owned(MinutesItem, owner),
                _owned(MeetingRecording, owner),
                MinutesItem.kind == "action_item",
                MinutesItem.completed.is_(False),
                MinutesItem.review_status.in_(("proposed", "confirmed")),
            )
            .order_by(
                MinutesItem.due_date.is_(None),
                MinutesItem.due_date.asc(),
                MinutesItem.updated_at.desc(),
                MinutesItem.id,
            )
            .limit(limit)
        )
        return list((await self.session.execute(query)).all())

    @staticmethod
    def _recording_list(owner: Owner) -> Select[tuple[MeetingRecording]]:
        return (
            select(MeetingRecording)
            .where(_owned(MeetingRecording, owner))
            .order_by(MeetingRecording.created_at.desc(), MeetingRecording.id.desc())
        )

    async def consent(self, owner: Owner, recording_id: UUID) -> RecordingConsent | None:
        return await self.session.scalar(
            select(RecordingConsent).where(
                RecordingConsent.recording_id == recording_id, _owned(RecordingConsent, owner)
            )
        )

    # --- upload ----------------------------------------------------------------------------

    async def begin_upload(
        self, owner: Owner, recording_id: UUID, stale_after: timedelta
    ) -> tuple[UUID, MeetingRecording]:
        """Take the single upload slot of a recording (fencing token). A second concurrent PUT
        gets 409; a slot abandoned for `stale_after` can be taken over."""
        token = uuid4()
        async with self._tx():
            row = await self.session.scalar(
                update(MeetingRecording)
                .where(
                    MeetingRecording.id == recording_id,
                    _owned(MeetingRecording, owner),
                    MeetingRecording.status == "UPLOADING",
                    MeetingRecording.audio_status == "pending",
                    (MeetingRecording.upload_token.is_(None))
                    | (MeetingRecording.upload_started_at < func.now() - stale_after),
                )
                .values(upload_token=token, upload_started_at=func.now())
                .returning(MeetingRecording)
            )
            if row is None:
                existing = await self.session.scalar(self._recording(owner, recording_id))
                if existing is None:
                    raise not_found()
                if existing.status == "UPLOADING" and existing.audio_status == "pending":
                    raise MeetingError(409, "upload_in_progress", "An upload is already running.")
                raise MeetingError(409, "already_uploaded", "The audio was already received.")
        return token, row

    async def finish_upload(
        self,
        owner: Owner,
        recording_id: UUID,
        token: UUID,
        *,
        size_bytes: int,
        audio_format: str,
        max_attempts: int,
    ) -> MeetingRecording | None:
        """Mark the audio present and queue exactly one job, in one transaction. Returns None
        when the slot was lost (cancelled, deleted, taken over): the caller discards the file."""
        async with self._tx():
            recording = await self.session.scalar(
                self._recording(owner, recording_id)
                .where(
                    MeetingRecording.upload_token == token,
                    MeetingRecording.status == "UPLOADING",
                )
                .with_for_update()
            )
            if recording is None:
                return None
            recording.audio_status = "present"
            recording.size_bytes = size_bytes
            recording.audio_format = audio_format
            recording.upload_token = None
            recording.status = "UPLOADED"
            recording.stage = "QUEUED"
            self.session.add(_new_job(recording, max_attempts))
        return recording

    async def release_upload(self, owner: Owner, recording_id: UUID, token: UUID) -> None:
        async with self._tx():
            await self.session.execute(
                update(MeetingRecording)
                .where(
                    MeetingRecording.id == recording_id,
                    _owned(MeetingRecording, owner),
                    MeetingRecording.upload_token == token,
                )
                .values(upload_token=None, upload_started_at=None)
            )

    # --- lifecycle -------------------------------------------------------------------------

    async def request_cancel(
        self, owner: Owner, recording_id: UUID, failed_retention: timedelta
    ) -> MeetingRecording:
        async with self._tx():
            recording = await self.session.scalar(
                self._recording(owner, recording_id).with_for_update()
            )
            if recording is None:
                raise not_found()
            if recording.status in FINAL_RECORDING_STATUSES:
                raise MeetingError(409, "already_finished", "The recording is already finished.")
            job = await self.session.scalar(
                select(TranscriptionJob)
                .where(
                    TranscriptionJob.recording_id == recording.id,
                    TranscriptionJob.status.in_(ACTIVE_JOB_STATUSES),
                )
                .with_for_update()
            )
            if job is not None and job.status == "LEASED":
                job.cancel_requested = True  # the worker sees it on its next heartbeat
            else:
                if job is not None:
                    job.status = "CANCELLED"
                    job.finished_at = func.now()
                recording.status = "CANCELLED"
                recording.upload_token = None
                if recording.audio_status == "present":
                    recording.audio_delete_after = datetime.now(UTC) + failed_retention
        await self.session.refresh(recording)
        return recording

    async def enqueue_again(
        self, owner: Owner, recording_id: UUID, *, allowed: Sequence[str], max_attempts: int
    ) -> MeetingRecording:
        """Manual retry (FAILED/CANCELLED) or a full re-transcription (READY)."""
        try:
            async with self._tx():
                recording = await self.session.scalar(
                    self._recording(owner, recording_id).with_for_update()
                )
                if recording is None:
                    raise not_found()
                if recording.status not in allowed:
                    raise MeetingError(409, "invalid_state", "Not possible in the current state.")
                if recording.audio_status != "present":
                    raise MeetingError(409, "audio_deleted", "The audio is no longer stored.")
                recording.status = "UPLOADED"
                recording.stage = "QUEUED"
                recording.progress_percent = 0
                recording.error_code = None
                recording.audio_delete_after = None  # held while the job runs
                self.session.add(_new_job(recording, max_attempts))
        except IntegrityError as error:  # the partial unique index: one active job only
            raise MeetingError(409, "job_exists", "The recording is already queued.") from error
        await self.session.refresh(recording)
        return recording

    async def delete(self, owner: Owner, recording_id: UUID) -> tuple[UUID, UUID] | None:
        """Hard delete. Rows go now (cascade: consent, job, transcript, minutes); the file is
        registered for deletion in the same transaction and unlinked by the caller after
        commit. A worker still processing it loses its lease on the next heartbeat."""
        async with self._tx():
            recording = await self.session.scalar(
                self._recording(owner, recording_id).with_for_update()
            )
            if recording is None:
                raise not_found()
            key = None
            if recording.audio_status != "deleted":
                key = (recording.organization_id, recording.storage_key)
                self.session.add(
                    MeetingAudioDeletion(
                        storage_key=recording.storage_key,
                        organization_id=recording.organization_id,
                    )
                )
            await self.hooks.recording_deleted(
                self.session, owner.organization_id, owner.owner_id, recording.id
            )
            await self.session.delete(recording)
        return key

    async def mark_audio_deleted(self, storage_key: UUID) -> None:
        async with self._tx():
            await self.session.execute(
                delete(MeetingAudioDeletion).where(MeetingAudioDeletion.storage_key == storage_key)
            )
            await self.session.execute(
                update(MeetingRecording)
                .where(MeetingRecording.storage_key == storage_key)
                .values(audio_status="deleted", audio_delete_after=None)
            )

    async def delete_audio(self, owner: Owner, recording_id: UUID) -> tuple[UUID, UUID]:
        async with self._tx():
            recording = await self.session.scalar(
                self._recording(owner, recording_id).with_for_update()
            )
            if recording is None:
                raise not_found()
            if recording.status in ACTIVE_RECORDING_STATUSES:
                raise MeetingError(409, "processing", "Cancel processing before deleting audio.")
            if recording.audio_status != "present":
                raise MeetingError(409, "audio_deleted", "The audio is no longer stored.")
            self.session.add(
                MeetingAudioDeletion(
                    storage_key=recording.storage_key,
                    organization_id=recording.organization_id,
                )
            )
            recording.audio_status = "deleted"
            recording.audio_delete_after = None
            return recording.organization_id, recording.storage_key

    # --- transcript ------------------------------------------------------------------------

    async def segments(
        self, owner: Owner, recording_id: UUID, after_index: int = -1, limit: int = 200
    ) -> list[TranscriptSegmentRow]:
        await self.get(owner, recording_id)
        rows = await self.session.scalars(
            select(TranscriptSegmentRow)
            .where(
                TranscriptSegmentRow.recording_id == recording_id,
                _owned(TranscriptSegmentRow, owner),
                TranscriptSegmentRow.idx > after_index,
            )
            .order_by(TranscriptSegmentRow.idx)
            .limit(limit)
        )
        return list(rows)

    async def speakers(self, owner: Owner, recording_id: UUID) -> list[MeetingSpeaker]:
        rows = await self.session.scalars(
            select(MeetingSpeaker)
            .where(MeetingSpeaker.recording_id == recording_id, _owned(MeetingSpeaker, owner))
            .order_by(MeetingSpeaker.label)
        )
        return list(rows)

    async def edit_segment(
        self, owner: Owner, recording_id: UUID, segment_id: UUID, new_text: str
    ) -> TranscriptSegmentRow:
        """Ordinary editing keeps the segment ID (citations stay valid, RC6 re-indexes it)."""
        async with self._tx():
            recording = await self.session.scalar(self._recording(owner, recording_id))
            if recording is None:
                raise not_found()
            if recording.status != "READY":
                raise MeetingError(409, "invalid_state", "The transcript is not ready.")
            segment = await self.session.scalar(
                select(TranscriptSegmentRow)
                .where(
                    TranscriptSegmentRow.id == segment_id,
                    TranscriptSegmentRow.recording_id == recording_id,
                    _owned(TranscriptSegmentRow, owner),
                )
                .with_for_update()
            )
            if segment is None:
                raise MeetingError(404, "not_found", "Segment not found.")
            if segment.original_text is None and new_text != segment.text:
                segment.original_text = segment.text
            segment.text = new_text
            segment.edited_at = datetime.now(UTC)
            await self.hooks.transcript_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )
        return segment

    async def rename_speakers(
        self, owner: Owner, recording_id: UUID, names: dict[str, str | None]
    ) -> list[MeetingSpeaker]:
        async with self._tx():
            await self.get(owner, recording_id)
            speakers = {
                s.label: s
                for s in await self.session.scalars(
                    select(MeetingSpeaker)
                    .where(
                        MeetingSpeaker.recording_id == recording_id,
                        _owned(MeetingSpeaker, owner),
                    )
                    .with_for_update()
                )
            }
            unknown = set(names) - set(speakers)
            if unknown:
                raise MeetingError(422, "unknown_speaker", "Unknown speaker label.")
            for label, name in names.items():
                speakers[label].display_name = (name or "").strip() or None
            await self.hooks.transcript_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )
        return sorted(speakers.values(), key=lambda s: s.label)

    # --- minutes ---------------------------------------------------------------------------

    async def minutes(self, owner: Owner, recording_id: UUID) -> MinutesBundle:
        await self.get(owner, recording_id)
        return await load_minutes(self.session, recording_id, owner)

    async def _editable_minutes(self, owner: Owner, recording_id: UUID) -> MeetingRecording:
        recording = await self.session.scalar(
            self._recording(owner, recording_id).with_for_update()
        )
        if recording is None:
            raise not_found()
        if recording.status != "READY":
            raise MeetingError(409, "invalid_state", "The minutes are not ready.")
        return recording

    async def _check_sources(
        self, owner: Owner, recording_id: UUID, segment_ids: Sequence[UUID]
    ) -> list[UUID]:
        unique = list(dict.fromkeys(segment_ids))
        if not unique:
            return []
        found = set(
            await self.session.scalars(
                select(TranscriptSegmentRow.id).where(
                    TranscriptSegmentRow.id.in_(unique),
                    TranscriptSegmentRow.recording_id == recording_id,
                    _owned(TranscriptSegmentRow, owner),
                )
            )
        )
        if found != set(unique):
            raise MeetingError(422, "invalid_source", "A source segment is not in this meeting.")
        return unique

    async def update_summary(self, owner: Owner, recording_id: UUID, summary: str) -> None:
        async with self._tx():
            await self._editable_minutes(owner, recording_id)
            result = await self.session.execute(
                update(MeetingMinutesRow)
                .where(
                    MeetingMinutesRow.recording_id == recording_id,
                    _owned(MeetingMinutesRow, owner),
                )
                .values(summary=summary, summary_origin="user")
            )
            if result.rowcount == 0:
                raise MeetingError(404, "not_found", "Minutes not found.")
            await self.hooks.minutes_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )

    async def add_item(
        self,
        owner: Owner,
        recording_id: UUID,
        *,
        kind: str,
        values: dict[str, Any],
        source_ids: Sequence[UUID],
    ) -> MinutesItem:
        async with self._tx():
            await self._editable_minutes(owner, recording_id)
            sources = await self._check_sources(owner, recording_id, source_ids)
            position = await self.session.scalar(
                select(func.coalesce(func.max(MinutesItem.position), -1) + 1).where(
                    MinutesItem.recording_id == recording_id, MinutesItem.kind == kind
                )
            )
            item = MinutesItem(
                id=uuid4(),
                recording_id=recording_id,
                organization_id=owner.organization_id,
                owner_id=owner.owner_id,
                kind=kind,
                position=position or 0,
                origin="user",
                review_status="confirmed",
                confirmed_at=datetime.now(UTC),
                edited=False,
                needs_review=False,
                **_item_fields(kind, values),
            )
            self.session.add(item)
            await self.session.flush()
            self.session.add_all(
                MinutesItemSource(item_id=item.id, segment_id=s, recording_id=recording_id)
                for s in sources
            )
            await self.hooks.minutes_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )
        return item

    async def _item(self, owner: Owner, recording_id: UUID, item_id: UUID) -> MinutesItem:
        item = await self.session.scalar(
            select(MinutesItem)
            .where(
                MinutesItem.id == item_id,
                MinutesItem.recording_id == recording_id,
                _owned(MinutesItem, owner),
            )
            .with_for_update()
        )
        if item is None:
            raise MeetingError(404, "not_found", "Item not found.")
        return item

    async def update_item(
        self,
        owner: Owner,
        recording_id: UUID,
        item_id: UUID,
        *,
        values: dict[str, Any],
        source_ids: Sequence[UUID] | None,
    ) -> MinutesItem:
        """User edits keep the item ID; an AI item stays `origin=ai` but is marked `edited`."""
        async with self._tx():
            await self._editable_minutes(owner, recording_id)
            item = await self._item(owner, recording_id, item_id)
            for name, value in _item_fields(item.kind, values).items():
                setattr(item, name, value)
            item.edited = True
            if source_ids is not None:
                sources = await self._check_sources(owner, recording_id, source_ids)
                await self.session.execute(
                    delete(MinutesItemSource).where(MinutesItemSource.item_id == item.id)
                )
                self.session.add_all(
                    MinutesItemSource(item_id=item.id, segment_id=s, recording_id=recording_id)
                    for s in sources
                )
                item.needs_review = False
            await self.hooks.minutes_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )
        return item

    async def review_item(
        self, owner: Owner, recording_id: UUID, item_id: UUID, verdict: str
    ) -> MinutesItem:
        async with self._tx():
            await self._editable_minutes(owner, recording_id)
            item = await self._item(owner, recording_id, item_id)
            if verdict in ("completed", "restored"):
                if item.kind != "action_item" or item.review_status != "confirmed":
                    raise MeetingError(409, "invalid_state", "Confirm the action item first.")
                item.completed = verdict == "completed"
            else:
                item.completed = False
                item.review_status = verdict
                item.confirmed_at = datetime.now(UTC) if verdict == "confirmed" else None
                if verdict == "confirmed":
                    item.needs_review = False
            await self.hooks.minutes_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )
        return item

    async def delete_item(self, owner: Owner, recording_id: UUID, item_id: UUID) -> None:
        async with self._tx():
            await self._editable_minutes(owner, recording_id)
            item = await self._item(owner, recording_id, item_id)
            await self.session.delete(item)
            await self.hooks.minutes_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )

    async def replace_ai_minutes(
        self,
        owner: Owner,
        recording_id: UUID,
        minutes: MeetingMinutes,
        generated_by: str,
        warnings: Sequence[str],
    ) -> None:
        """Manual regeneration: same rules as after transcription (user work is preserved)."""
        async with self._tx():
            recording = await self._editable_minutes(owner, recording_id)
            segment_ids = list(
                await self.session.scalars(
                    select(TranscriptSegmentRow.id)
                    .where(TranscriptSegmentRow.recording_id == recording_id)
                    .order_by(TranscriptSegmentRow.idx)
                )
            )
            await write_minutes(
                self.session,
                recording,
                minutes,
                segment_ids,
                generated_by=generated_by,
                warnings=warnings,
                transcript_replaced=False,
            )
            await self.hooks.minutes_changed(
                self.session, owner.organization_id, owner.owner_id, recording_id
            )

    async def transcript_for_minutes(self, owner: Owner, recording_id: UUID) -> Transcript:
        """The current (possibly edited) transcript as the extractor input."""
        from copilot_api.transcription.provider import TranscriptSegment

        recording = await self.get(owner, recording_id)
        rows = await self.session.scalars(
            select(TranscriptSegmentRow)
            .where(
                TranscriptSegmentRow.recording_id == recording_id,
                _owned(TranscriptSegmentRow, owner),
            )
            .order_by(TranscriptSegmentRow.idx)
        )
        segments = tuple(
            TranscriptSegment(r.start_ms, r.end_ms, r.text, r.speaker_label, r.confidence)
            for r in rows
        )
        duration = max([recording.duration_ms or 0, *(s.end_ms for s in segments)])
        return Transcript(
            recording.language,
            duration,
            segments,
            recording.transcript_provider or "unknown",
            recording.transcript_model or "unknown",
        )


# --- shared writers (API regeneration and the worker's complete()) ------------------------


def _new_job(recording: MeetingRecording, max_attempts: int) -> TranscriptionJob:
    return TranscriptionJob(
        id=uuid4(),
        recording_id=recording.id,
        organization_id=recording.organization_id,
        owner_id=recording.owner_id,
        kind="transcribe",
        status="QUEUED",
        attempts=0,
        max_attempts=max_attempts,
        lease_generation=0,
        cancel_requested=False,
    )


def _item_fields(kind: str, values: dict[str, Any]) -> dict[str, Any]:
    allowed = {"text"} if kind == "decision" else {"text", "assignee", "due_date", "due_text"}
    result = {k: v for k, v in values.items() if k in allowed}
    if "text" in result:
        result["text"] = str(result["text"]).strip()[:500]
        if not result["text"]:
            raise MeetingError(422, "invalid_item", "The text must not be empty.")
    return result


async def load_minutes(session: AsyncSession, recording_id: UUID, owner: Owner) -> MinutesBundle:
    minutes = await session.scalar(
        select(MeetingMinutesRow).where(
            MeetingMinutesRow.recording_id == recording_id, _owned(MeetingMinutesRow, owner)
        )
    )
    items = list(
        await session.scalars(
            select(MinutesItem)
            .where(MinutesItem.recording_id == recording_id, _owned(MinutesItem, owner))
            .order_by(MinutesItem.kind, MinutesItem.position)
        )
    )
    sources: dict[UUID, list[UUID]] = {item.id: [] for item in items}
    if items:
        rows = await session.execute(
            select(MinutesItemSource.item_id, MinutesItemSource.segment_id)
            .join(
                TranscriptSegmentRow,
                and_(
                    TranscriptSegmentRow.id == MinutesItemSource.segment_id,
                    TranscriptSegmentRow.recording_id == MinutesItemSource.recording_id,
                ),
            )
            .where(MinutesItemSource.recording_id == recording_id)
            .order_by(TranscriptSegmentRow.idx)
        )
        for item_id, segment_id in rows:
            sources.setdefault(item_id, []).append(segment_id)
    return MinutesBundle(minutes, items, sources)


def _key(text_value: str) -> str:
    return normalize_text(text_value)


async def write_minutes(
    session: AsyncSession,
    recording: MeetingRecording,
    minutes: MeetingMinutes | None,
    segment_ids: Sequence[UUID],
    *,
    generated_by: str,
    warnings: Sequence[str],
    transcript_replaced: bool,
) -> None:
    """Replace AI-proposed items and keep the owner's work.

    * kept as they are: items written by the user, edited, confirmed or rejected;
      after a full re-transcription their citations are gone (cascade) and they are flagged
      `needs_review`, so an old citation never points at new text;
    * an untouched AI item whose text is unchanged keeps its `item_id` (stable for RC6);
    * a user-written summary is kept.
    """
    owner = Owner(recording.organization_id, recording.owner_id)
    existing = await session.scalar(
        select(MeetingMinutesRow).where(MeetingMinutesRow.recording_id == recording.id)
    )
    old_items = list(
        await session.scalars(select(MinutesItem).where(MinutesItem.recording_id == recording.id))
    )
    keep = [
        item
        for item in old_items
        if item.origin == "user" or item.edited or item.review_status != "proposed"
    ]
    reusable = {(item.kind, _key(item.text)): item.id for item in old_items if item not in keep}
    for item in old_items:
        if item not in keep:
            await session.delete(item)
    await session.flush()
    if transcript_replaced:
        for item in keep:
            item.needs_review = True

    summary = minutes.summary if minutes else ""
    open_questions = list(minutes.open_questions) if minutes else []
    if existing is None:
        existing = MeetingMinutesRow(
            recording_id=recording.id,
            organization_id=owner.organization_id,
            owner_id=owner.owner_id,
            summary=summary,
            summary_origin="ai",
            open_questions=open_questions,
            generated_by=generated_by,
            transcript_revision=recording.transcript_revision,
            warnings=list(warnings),
        )
        session.add(existing)
    else:
        if existing.summary_origin != "user":
            existing.summary = summary
        existing.open_questions = open_questions
        existing.generated_by = generated_by
        existing.transcript_revision = recording.transcript_revision
        existing.warnings = list(warnings)
        existing.generated_at = datetime.now(UTC)
    if minutes is None:
        await session.flush()
        return

    kept_keys = {(item.kind, _key(item.text)) for item in keep}
    positions = {
        kind: max([i.position for i in keep if i.kind == kind], default=-1) + 1
        for kind in ("decision", "action_item")
    }
    new_sources: list[MinutesItemSource] = []

    def add(kind: str, text_value: str, refs: Sequence[int], **extra: Any) -> None:
        key = (kind, _key(text_value))
        if key in kept_keys:  # the owner already has this item (edited or confirmed)
            return
        item_id = reusable.pop(key, None) or uuid4()
        session.add(
            MinutesItem(
                id=item_id,
                recording_id=recording.id,
                organization_id=owner.organization_id,
                owner_id=owner.owner_id,
                kind=kind,
                position=positions[kind],
                text=text_value,
                origin="ai",
                review_status="proposed",
                edited=False,
                needs_review=False,
                **extra,
            )
        )
        positions[kind] += 1
        for ref in dict.fromkeys(refs):
            if 0 <= ref < len(segment_ids):
                new_sources.append(
                    MinutesItemSource(
                        item_id=item_id, segment_id=segment_ids[ref], recording_id=recording.id
                    )
                )

    for decision in minutes.decisions:
        add("decision", decision.text, decision.source_segments)
    for action in minutes.action_items:
        add(
            "action_item",
            action.text,
            action.source_segments,
            assignee=action.assignee,
            due_date=action.due_date,
            due_text=action.due_text,
        )
    await session.flush()
    session.add_all(new_sources)
    await session.flush()


async def replace_transcript(
    session: AsyncSession, recording: MeetingRecording, transcript: Transcript
) -> list[UUID]:
    """Full (re-)transcription: new segment UUIDs, revision + 1. Citations of the old segments
    are removed by the cascade; speaker names are kept for labels that still exist."""
    await session.execute(
        delete(TranscriptSegmentRow).where(TranscriptSegmentRow.recording_id == recording.id)
    )
    ids: list[UUID] = []
    rows = []
    speaking: dict[str, int] = {}
    for index, segment in enumerate(transcript.segments):
        segment_id = uuid4()
        ids.append(segment_id)
        rows.append(
            TranscriptSegmentRow(
                id=segment_id,
                recording_id=recording.id,
                organization_id=recording.organization_id,
                owner_id=recording.owner_id,
                idx=index,
                start_ms=segment.start_ms,
                end_ms=segment.end_ms,
                speaker_label=segment.speaker,
                text=segment.text[:4000],
                confidence=segment.confidence,
            )
        )
        if segment.speaker:
            speaking[segment.speaker] = speaking.get(segment.speaker, 0) + (
                segment.end_ms - segment.start_ms
            )
    session.add_all(rows)
    old = {
        s.label: s
        for s in await session.scalars(
            select(MeetingSpeaker).where(MeetingSpeaker.recording_id == recording.id)
        )
    }
    for label, speaker in old.items():
        if label not in speaking:
            await session.delete(speaker)
    for label, total in speaking.items():
        if label in old:
            old[label].speaking_ms = total
        else:
            session.add(
                MeetingSpeaker(
                    recording_id=recording.id,
                    organization_id=recording.organization_id,
                    owner_id=recording.owner_id,
                    label=label,
                    speaking_ms=total,
                )
            )
    recording.transcript_revision += 1
    await session.flush()
    return ids


def meeting_date(recording: MeetingRecording) -> date | None:
    """Calendar date of the meeting in the zone the client gave; no zone → no date."""
    if recording.meeting_at is None or not recording.meeting_timezone:
        return None
    from copilot_api.transcription.timezones import to_zone

    zone = to_zone(recording.meeting_timezone)
    return recording.meeting_at.astimezone(zone).date() if zone else None

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.semantic.interfaces import SemanticDocument
from copilot_api.infrastructure.semantic.sources import (
    SemanticSourceSnapshot,
    compute_content_hash,
)
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import SourceDetail
from copilot_api.transcription.models import (
    MeetingMinutesRow,
    MeetingRecording,
    MeetingSpeaker,
    MinutesItem,
    MinutesItemSource,
    TranscriptSegmentRow,
)


class PostgresMeetingSemanticSourceRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> list[SemanticSourceSnapshot]:
        recordings = await self._recordings(organization_id, owner_id, None)
        return [await self._snapshot(recording) for recording in recordings]

    async def get_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID],
    ) -> list[SemanticSourceSnapshot]:
        if not source_ids:
            return []
        recordings = await self._recordings(organization_id, owner_id, source_ids)
        return [await self._snapshot(recording) for recording in recordings]

    async def _recordings(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID] | None,
    ) -> list[MeetingRecording]:
        query = (
            select(MeetingRecording)
            .where(
                MeetingRecording.organization_id == organization_id,
                MeetingRecording.owner_id == owner_id,
                MeetingRecording.status == "READY",
            )
            .order_by(MeetingRecording.created_at, MeetingRecording.id)
        )
        if source_ids is not None:
            query = query.where(MeetingRecording.id.in_(source_ids))
        return list((await self.session.execute(query)).scalars())

    async def _snapshot(self, recording: MeetingRecording) -> SemanticSourceSnapshot:
        segments = (
            (
                await self.session.execute(
                    select(TranscriptSegmentRow)
                    .where(
                        TranscriptSegmentRow.recording_id == recording.id,
                        TranscriptSegmentRow.organization_id == recording.organization_id,
                        TranscriptSegmentRow.owner_id == recording.owner_id,
                    )
                    .order_by(TranscriptSegmentRow.idx)
                )
            )
            .scalars()
            .all()
        )
        speakers = (
            (
                await self.session.execute(
                    select(MeetingSpeaker).where(
                        MeetingSpeaker.recording_id == recording.id,
                        MeetingSpeaker.organization_id == recording.organization_id,
                        MeetingSpeaker.owner_id == recording.owner_id,
                    )
                )
            )
            .scalars()
            .all()
        )
        minutes = (
            await self.session.execute(
                select(MeetingMinutesRow).where(
                    MeetingMinutesRow.recording_id == recording.id,
                    MeetingMinutesRow.organization_id == recording.organization_id,
                    MeetingMinutesRow.owner_id == recording.owner_id,
                )
            )
        ).scalar_one_or_none()
        items = (
            (
                await self.session.execute(
                    select(MinutesItem)
                    .where(
                        MinutesItem.recording_id == recording.id,
                        MinutesItem.organization_id == recording.organization_id,
                        MinutesItem.owner_id == recording.owner_id,
                        MinutesItem.review_status != "rejected",
                    )
                    .order_by(MinutesItem.kind, MinutesItem.position)
                )
            )
            .scalars()
            .all()
        )
        sources = (
            (
                await self.session.execute(
                    select(MinutesItemSource).where(MinutesItemSource.recording_id == recording.id)
                )
            )
            .scalars()
            .all()
        )
        speaker_names = {speaker.label: speaker.display_name for speaker in speakers}
        source_segment_ids = {}
        for source in sources:
            source_segment_ids.setdefault(source.item_id, []).append(str(source.segment_id))
        origin = DataOrigin.DEMO if recording.transcript_provider == "mock" else DataOrigin.LIVE
        # A failed or disabled extractor leaves a row with an empty summary.
        # Publish the transcript without creating a fictitious minutes document.
        minutes_text = _minutes_content(minutes) if minutes is not None else ""
        source = SourceDetail(
            source_id=recording.id,
            tenant_id=recording.organization_id,
            owner_id=recording.owner_id,
            external_id=f"recording:{recording.id}",
            source_type="meeting_minutes" if minutes_text else "transcript_segment",
            title=recording.title,
            content=minutes_text
            or "\n".join(segment.text for segment in segments).strip()
            or recording.title,
            source_timestamp=recording.meeting_at or recording.created_at,
            source_url=None,
            data_origin=origin,
        )
        documents = []
        for segment in segments:
            speaker_name = speaker_names.get(segment.speaker_label)
            metadata = {
                "title": recording.title,
                "segment_index": segment.idx,
                "speaker_label": segment.speaker_label,
                "display_name": speaker_name,
                "mock_transcript": recording.transcript_provider == "mock",
            }
            content = segment.text
            if speaker_name:
                content = f"{speaker_name}: {content}"
            documents.append(
                _document(
                    recording,
                    source_type="transcript_segment",
                    segment_id=str(segment.id),
                    content=content,
                    metadata=metadata,
                    created_at=segment.created_at,
                    updated_at=segment.edited_at or recording.updated_at,
                    start_time=segment.start_ms / 1000,
                    end_time=segment.end_ms / 1000,
                )
            )
        if minutes is not None and minutes_text:
            documents.append(
                _document(
                    recording,
                    source_type="meeting_minutes",
                    segment_id=None,
                    content=minutes_text,
                    metadata={
                        "title": recording.title,
                        "schema_version": minutes.schema_version,
                        "generated_by": minutes.generated_by,
                        "transcript_revision": minutes.transcript_revision,
                        "summary_origin": minutes.summary_origin,
                        "mock_transcript": recording.transcript_provider == "mock",
                    },
                    created_at=minutes.generated_at,
                    updated_at=minutes.updated_at,
                )
            )
        for item in items:
            metadata = {
                "title": recording.title,
                "kind": item.kind,
                "origin": item.origin,
                "review_status": item.review_status,
                "edited": item.edited,
                "needs_review": item.needs_review,
                "assignee": item.assignee,
                "due_date": item.due_date.isoformat() if item.due_date else None,
                "due_text": item.due_text,
                "source_segment_ids": source_segment_ids.get(item.id, []),
                "mock_transcript": recording.transcript_provider == "mock",
            }
            documents.append(
                _document(
                    recording,
                    source_type=(
                        "meeting_decision" if item.kind == "decision" else "meeting_action_item"
                    ),
                    segment_id=str(item.id),
                    content=_item_content(item),
                    metadata=metadata,
                    created_at=item.created_at,
                    updated_at=item.updated_at,
                )
            )
        return SemanticSourceSnapshot(
            source=source,
            created_at=recording.created_at,
            updated_at=recording.updated_at,
            documents=documents,
        )


def _document(
    recording: MeetingRecording,
    *,
    source_type: str,
    segment_id: str | None,
    content: str,
    metadata: dict,
    created_at: datetime,
    updated_at: datetime,
    start_time: float | None = None,
    end_time: float | None = None,
) -> SemanticDocument:
    metadata = {key: value for key, value in metadata.items() if value is not None}
    content = f"{recording.title}\n\n{content}"
    return SemanticDocument(
        organization_id=recording.organization_id,
        owner_id=recording.owner_id,
        source_id=str(recording.id),
        source_type=source_type,
        content=content,
        content_hash=compute_content_hash(
            source_type,
            str(recording.id),
            segment_id,
            content,
            metadata,
        ),
        created_at=created_at,
        updated_at=max(created_at, updated_at),
        metadata=metadata,
        segment_id=segment_id,
        start_time=start_time,
        end_time=end_time,
    )


def _minutes_content(minutes: MeetingMinutesRow) -> str:
    questions = "\n".join(f"Открытый вопрос: {question}" for question in minutes.open_questions)
    return f"{minutes.summary}\n{questions}".strip()


def _item_content(item: MinutesItem) -> str:
    parts = [item.text]
    if item.assignee:
        parts.append(f"Ответственный: {item.assignee}")
    if item.due_date:
        parts.append(f"Срок: {item.due_date.isoformat()}")
    if item.due_text:
        parts.append(f"Формулировка срока: {item.due_text}")
    return "\n".join(parts)

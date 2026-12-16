import hashlib
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.semantic.indexing_jobs import IndexingJob, IndexingOperation
from copilot_api.infrastructure.semantic.meetings import PostgresMeetingSemanticSourceRepository
from copilot_api.infrastructure.semantic.postgres import PostgresSemanticSourceRepository
from copilot_api.infrastructure.semantic.postgres_indexing_jobs import PostgresIndexingJobRepository
from copilot_api.transcription.models import MeetingRecording

_RECORDING_SOURCE_TYPE = "meeting_recording"


class SemanticIndexHooks:
    async def transcript_ready(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        recording_id: UUID,
    ) -> None:
        await self._upsert(session, organization_id, owner_id, recording_id)

    async def transcript_changed(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        recording_id: UUID,
    ) -> None:
        await self._upsert(session, organization_id, owner_id, recording_id)

    async def minutes_changed(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        recording_id: UUID,
    ) -> None:
        await self._upsert(session, organization_id, owner_id, recording_id)

    async def recording_deleted(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        recording_id: UUID,
    ) -> None:
        await self._enqueue(
            session,
            organization_id,
            owner_id,
            recording_id,
            IndexingOperation.DELETE,
            hashlib.sha256(b"deleted-recording").hexdigest(),
        )

    async def source_upsert(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        source_id: UUID,
    ) -> None:
        snapshots = await PostgresSemanticSourceRepository(session).get_sources(
            organization_id, owner_id, {source_id}
        )
        document_hashes = sorted(
            document.content_hash for snapshot in snapshots for document in snapshot.documents
        )
        if not document_hashes:
            return
        await self._enqueue(
            session,
            organization_id,
            owner_id,
            source_id,
            IndexingOperation.UPSERT,
            hashlib.sha256("\n".join(document_hashes).encode("ascii")).hexdigest(),
            source_type="source_message",
        )

    async def source_deleted(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        source_id: UUID,
    ) -> None:
        await self._enqueue(
            session,
            organization_id,
            owner_id,
            source_id,
            IndexingOperation.DELETE,
            hashlib.sha256(b"deleted-source-message").hexdigest(),
            source_type="source_message",
        )

    async def _upsert(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        recording_id: UUID,
    ) -> None:
        recording = (
            await session.execute(
                select(MeetingRecording).where(
                    MeetingRecording.id == recording_id,
                    MeetingRecording.organization_id == organization_id,
                    MeetingRecording.owner_id == owner_id,
                    MeetingRecording.status == "READY",
                )
            )
        ).scalar_one_or_none()
        if recording is None:
            return
        snapshots = await PostgresMeetingSemanticSourceRepository(session).get_sources(
            organization_id,
            owner_id,
            {recording_id},
        )
        document_hashes = sorted(
            document.content_hash for snapshot in snapshots for document in snapshot.documents
        )
        content_hash = hashlib.sha256("\n".join(document_hashes).encode("ascii")).hexdigest()
        await self._enqueue(
            session,
            organization_id,
            owner_id,
            recording_id,
            IndexingOperation.UPSERT,
            content_hash,
        )

    async def _enqueue(
        self,
        session: AsyncSession,
        organization_id: UUID,
        owner_id: UUID,
        recording_id: UUID,
        operation: IndexingOperation,
        content_hash: str,
        source_type: str = _RECORDING_SOURCE_TYPE,
    ) -> None:
        now = datetime.now(UTC)
        await PostgresIndexingJobRepository(session).enqueue(
            IndexingJob(
                organization_id=organization_id,
                owner_id=owner_id,
                source_type=source_type,
                source_id=str(recording_id),
                operation=operation,
                content_hash=content_hash,
                next_attempt_at=now,
                created_at=now,
                updated_at=now,
            )
        )

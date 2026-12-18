from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import (
    CalendarEventRecord,
    SourceMessage,
    selected_source,
)
from copilot_api.infrastructure.semantic.sources import (
    INDEXABLE_SOURCE_TYPES,
    SemanticSourceSnapshot,
    map_source_to_documents,
)
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import SourceDetail


class PostgresSemanticSourceRepository:
    def __init__(
        self,
        session: AsyncSession,
        max_segment_chars: int = 1200,
        overlap_chars: int = 200,
    ) -> None:
        self.session = session
        self.max_segment_chars = max_segment_chars
        self.overlap_chars = overlap_chars

    async def list_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> list[SemanticSourceSnapshot]:
        return await self._query(organization_id, owner_id, None)

    async def get_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID],
    ) -> list[SemanticSourceSnapshot]:
        if not source_ids:
            return []
        return await self._query(organization_id, owner_id, source_ids)

    async def _query(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID] | None,
    ) -> list[SemanticSourceSnapshot]:
        filters = (
            SourceMessage.organization_id == organization_id,
            SourceMessage.owner_id == owner_id,
            SourceMessage.source_type.in_(sorted(INDEXABLE_SOURCE_TYPES)),
            selected_source(),
        )
        query = (
            select(SourceMessage, CalendarEventRecord)
            .outerjoin(
                CalendarEventRecord,
                CalendarEventRecord.source_message_id == SourceMessage.id,
            )
            .where(*filters)
            .order_by(SourceMessage.source_timestamp, SourceMessage.id)
        )
        if source_ids is not None:
            query = query.where(SourceMessage.id.in_(source_ids))
        rows = (await self.session.execute(query)).all()
        return [self._snapshot(source, calendar_event) for source, calendar_event in rows]

    def _snapshot(
        self,
        source: SourceMessage,
        calendar_event: CalendarEventRecord | None,
    ) -> SemanticSourceSnapshot:
        content = source.content
        if calendar_event is not None:
            details = [
                f"Начало: {calendar_event.start_at.isoformat()} ({calendar_event.time_zone})",
                f"Окончание: {calendar_event.end_at.isoformat()} ({calendar_event.time_zone})",
                f"Статус: {calendar_event.status}",
            ]
            if calendar_event.location:
                details.append(f"Место: {calendar_event.location}")
            content = f"{content}\n\n" + "\n".join(details)
        detail = SourceDetail(
            source_id=source.id,
            tenant_id=source.organization_id,
            owner_id=source.owner_id,
            external_id=source.external_id,
            source_type=source.source_type,
            title=source.title,
            content=content,
            source_timestamp=source.source_timestamp,
            source_url=source.source_url,
            data_origin=DataOrigin(source.data_origin),
        )
        updated_at = calendar_event.updated_at if calendar_event is not None else source.created_at
        return SemanticSourceSnapshot(
            source=detail,
            created_at=source.created_at,
            updated_at=updated_at,
            documents=map_source_to_documents(
                detail,
                created_at=source.created_at,
                updated_at=updated_at,
                max_segment_chars=self.max_segment_chars,
                overlap_chars=self.overlap_chars,
            ),
        )

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.core.config import Settings
from copilot_api.infrastructure.calendar.models import (
    CalendarAuthenticationError,
    CalendarBatch,
    CalendarError,
    CalendarEvent,
    CalendarInfo,
)
from copilot_api.infrastructure.calendar.provider import CalendarProvider
from copilot_api.infrastructure.credentials import CredentialCipher, CredentialEncryptionError
from copilot_api.infrastructure.database.models import (
    AnalysisResult,
    CalendarCollection,
    CalendarEventRecord,
    CalendarSyncState,
    Connection,
    IntegrationCredential,
    SourceMessage,
)
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.calendar import (
    CalendarCollectionView,
    CalendarEventsResponse,
    CalendarEventView,
    CalendarSyncResponse,
    DailyCalendarLoad,
)
from copilot_api.schemas.common import DataOrigin, IntegrationState
from copilot_api.schemas.dashboard import IntegrationStatus, SourceDetail
from copilot_api.services.locking import run_owner_integration_lock
from copilot_api.services.workflow import AnalysisWorkflowService

_PROVIDER = "yandex_calendar"
_SOURCE_NAMESPACE = UUID("66666666-6666-4666-8666-666666666666")
_DETAIL_UNVERIFIED = "Yandex Calendar credentials saved; CalDAV verification has not completed."
_DETAIL_VERIFIED = "Yandex Calendar credentials verified; no successful sync yet."
_DETAIL_SYNCED = "Yandex Calendar synchronized read-only."
_DETAIL_AUTH_ERROR = "Calendar authentication failed; reconnect with a new app password."
_DETAIL_NETWORK_ERROR = "Calendar temporarily unavailable; retry synchronization later."
_DETAIL_REVOKED = "Yandex Calendar access revoked; credentials deleted."


class CalendarIntegrationError(Exception):
    pass


class CalendarService:
    def __init__(
        self,
        session: AsyncSession,
        client: CalendarProvider,
        cipher: CredentialCipher,
        settings: Settings,
    ) -> None:
        self.session = session
        self.client = client
        self.cipher = cipher
        self.settings = settings

    async def connect(
        self,
        principal: Principal,
        email: str,
        password: str,
    ) -> IntegrationStatus:
        return await run_owner_integration_lock(
            self.session,
            principal,
            _PROVIDER,
            lambda: self._connect(principal, email, password),
        )

    async def _connect(
        self,
        principal: Principal,
        email: str,
        password: str,
    ) -> IntegrationStatus:
        connection = await self._connection(principal)
        normalized_email = email.strip().lower()
        if connection is None:
            connection = Connection(
                organization_id=principal.organization_id,
                owner_id=principal.user_id,
                provider=_PROVIDER,
                detail=_DETAIL_UNVERIFIED,
            )
            self.session.add(connection)
            await self.session.flush()
        elif connection.provider_account_id not in {None, normalized_email}:
            await self._delete_connection_data(connection)
        connection.provider_account_id = normalized_email
        connection.folder = None
        connection.sync_cursor = None
        connection.last_sync_at = None
        connection.status = IntegrationState.NOT_CONFIGURED.value
        connection.detail = _DETAIL_UNVERIFIED
        connection.data_origin = self.client.data_origin.value
        credential = await self._credential(connection)
        ciphertext = self.cipher.encrypt_credentials(normalized_email, password)
        if credential is None:
            self.session.add(
                IntegrationCredential(connection_id=connection.id, ciphertext=ciphertext)
            )
        else:
            credential.ciphertext = ciphertext
        await self.session.commit()
        return _integration_status(connection, True)

    async def verify(self, principal: Principal) -> IntegrationStatus:
        return await run_owner_integration_lock(
            self.session,
            principal,
            _PROVIDER,
            lambda: self._verify(principal),
        )

    async def _verify(self, principal: Principal) -> IntegrationStatus:
        connection = await self._connection(principal)
        credential = await self._credential(connection) if connection is not None else None
        if connection is None or credential is None or connection.provider_account_id is None:
            raise CalendarIntegrationError("Yandex Calendar is not connected.")
        try:
            username, password = self.cipher.decrypt_credentials(credential.ciphertext)
            calendars = await self.client.list_calendars(username, password)
        except CalendarAuthenticationError:
            await self._record_failure(connection, _DETAIL_AUTH_ERROR, IntegrationState.ERROR)
            raise
        except (CalendarError, CredentialEncryptionError):
            await self._record_failure(connection, _DETAIL_NETWORK_ERROR)
            raise
        existing = await self._collections(connection)
        by_external_id = {item.calendar_id: item for item in existing}
        for calendar in calendars:
            record = by_external_id.get(calendar.calendar_id)
            if record is None:
                self.session.add(
                    CalendarCollection(
                        connection_id=connection.id,
                        calendar_id=calendar.calendar_id,
                        href=calendar.href,
                        name=calendar.name,
                        color=calendar.color,
                        selected=False,
                        sync_token=None,
                    )
                )
            else:
                record.href = calendar.href
                record.name = calendar.name
                record.color = calendar.color
        connection.status = IntegrationState.CONNECTED.value
        connection.detail = (
            _DETAIL_SYNCED if connection.last_sync_at is not None else _DETAIL_VERIFIED
        )
        await self.session.commit()
        return _integration_status(connection, True)

    async def list_calendars(self, principal: Principal) -> list[CalendarCollectionView]:
        connection = await self._connection(principal)
        if connection is None:
            return []
        return [_collection_view(item) for item in await self._collections(connection)]

    async def select_calendars(
        self,
        principal: Principal,
        calendar_ids: list[str],
    ) -> list[CalendarCollectionView]:
        return await run_owner_integration_lock(
            self.session,
            principal,
            _PROVIDER,
            lambda: self._select_calendars(principal, calendar_ids),
        )

    async def _select_calendars(
        self,
        principal: Principal,
        calendar_ids: list[str],
    ) -> list[CalendarCollectionView]:
        connection = await self._connection(principal)
        if connection is None:
            raise CalendarIntegrationError("Yandex Calendar is not connected.")
        collections = await self._collections(connection)
        known = {item.calendar_id for item in collections}
        selected = set(calendar_ids)
        if not selected.issubset(known):
            raise CalendarIntegrationError("Unknown calendar selection.")
        for collection in collections:
            collection.selected = collection.calendar_id in selected
        await self.session.commit()
        return [_collection_view(item) for item in collections]

    async def sync(
        self,
        principal: Principal,
        workflow: AnalysisWorkflowService | None = None,
    ) -> CalendarSyncResponse:
        return await run_owner_integration_lock(
            self.session,
            principal,
            _PROVIDER,
            lambda: self._sync(principal, workflow),
        )

    async def _sync(
        self,
        principal: Principal,
        workflow: AnalysisWorkflowService | None,
    ) -> CalendarSyncResponse:
        connection = await self._connection(principal)
        credential = await self._credential(connection) if connection is not None else None
        if connection is None or credential is None or connection.provider_account_id is None:
            raise CalendarIntegrationError("Yandex Calendar is not connected.")
        collections = [item for item in await self._collections(connection) if item.selected]
        if not collections:
            raise CalendarIntegrationError("No calendars selected for synchronization.")
        now = datetime.now(UTC)
        range_start = now - timedelta(days=self.settings.calendar_sync_past_days)
        range_end = now + timedelta(days=self.settings.calendar_sync_future_days)
        try:
            username, password = self.cipher.decrypt_credentials(credential.ciphertext)
            batch = await self.client.fetch_events(
                username,
                password,
                [_collection_info(item) for item in collections],
                range_start,
                range_end,
            )
        except CalendarAuthenticationError:
            await self._record_failure(connection, _DETAIL_AUTH_ERROR, IntegrationState.ERROR)
            raise
        except (CalendarError, CredentialEncryptionError):
            await self._record_failure(connection, _DETAIL_NETWORK_ERROR)
            raise

        imported = 0
        updated = 0
        deleted = 0
        analyzed = 0
        for collection in collections:
            result = await self._apply_collection_batch(
                principal,
                collection,
                batch,
                range_start,
                range_end,
                workflow,
            )
            imported += result[0]
            updated += result[1]
            deleted += result[2]
            analyzed += result[3]
            collection.sync_token = batch.sync_tokens.get(collection.calendar_id)
            await self.session.commit()

        state = await self.session.get(CalendarSyncState, connection.id)
        if state is None:
            state = CalendarSyncState(connection_id=connection.id)
            self.session.add(state)
        state.last_window_start = range_start
        state.last_window_end = range_end
        state.last_successful_sync_at = now
        connection.status = IntegrationState.CONNECTED.value
        connection.last_sync_at = now
        connection.detail = _DETAIL_SYNCED
        await self.session.commit()
        return CalendarSyncResponse(
            connection_id=connection.id,
            imported_events=imported,
            updated_events=updated,
            deleted_events=deleted,
            analyzed_events=analyzed,
            range_start=range_start,
            range_end=range_end,
        )

    async def _apply_collection_batch(
        self,
        principal: Principal,
        collection: CalendarCollection,
        batch: CalendarBatch,
        range_start: datetime,
        range_end: datetime,
        workflow: AnalysisWorkflowService | None,
    ) -> tuple[int, int, int, int]:
        imported = updated = deleted = analyzed = 0
        owner_filters = (
            CalendarEventRecord.organization_id == principal.organization_id,
            CalendarEventRecord.owner_id == principal.user_id,
        )
        events = [event for event in batch.events if event.calendar_id == collection.calendar_id]
        for href in batch.deleted_hrefs:
            records = (
                (
                    await self.session.execute(
                        select(CalendarEventRecord).where(
                            *owner_filters,
                            CalendarEventRecord.resource_href == href,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for record in records:
                await self._delete_event(record)
                deleted += 1

        by_resource: dict[str, list[CalendarEvent]] = {}
        for event in events:
            by_resource.setdefault(event.resource_href, []).append(event)
        for href, resource_events in by_resource.items():
            incoming_ids = {event.occurrence_id for event in resource_events}
            existing_resource = (
                (
                    await self.session.execute(
                        select(CalendarEventRecord).where(
                            *owner_filters,
                            CalendarEventRecord.resource_href == href,
                            CalendarEventRecord.start_at < range_end,
                            CalendarEventRecord.end_at >= range_start,
                        )
                    )
                )
                .scalars()
                .all()
            )
            for event in resource_events:
                if event.status == "CANCELLED":
                    existing = await self._event_by_occurrence(collection, event.occurrence_id)
                    if existing is not None:
                        await self._delete_event(existing)
                        deleted += 1
                    continue
                result, analysis_count = await self._upsert_event(
                    principal,
                    collection,
                    event,
                    workflow,
                )
                if result == "imported":
                    imported += 1
                elif result == "updated":
                    updated += 1
                analyzed += analysis_count
            for existing in existing_resource:
                if existing.occurrence_id not in incoming_ids:
                    await self._delete_event(existing)
                    deleted += 1

        if collection.calendar_id in batch.full_sync_calendar_ids:
            existing_range = (
                (
                    await self.session.execute(
                        select(CalendarEventRecord).where(
                            *owner_filters,
                            CalendarEventRecord.calendar_id == collection.id,
                            CalendarEventRecord.start_at < range_end,
                            CalendarEventRecord.end_at >= range_start,
                        )
                    )
                )
                .scalars()
                .all()
            )
            incoming_ids = {event.occurrence_id for event in events}
            for existing in existing_range:
                if existing.occurrence_id not in incoming_ids:
                    await self._delete_event(existing)
                    deleted += 1
        return imported, updated, deleted, analyzed

    async def _upsert_event(
        self,
        principal: Principal,
        collection: CalendarCollection,
        event: CalendarEvent,
        workflow: AnalysisWorkflowService | None,
    ) -> tuple[str, int]:
        content_hash = _event_content_hash(event)
        existing = await self._event_by_occurrence(collection, event.occurrence_id)
        if (
            existing is not None
            and existing.etag == event.etag
            and existing.content_hash == content_hash
        ):
            return "unchanged", 0
        source_id = uuid5(
            _SOURCE_NAMESPACE,
            f"{principal.organization_id}:{principal.user_id}:{collection.calendar_id}:{event.occurrence_id}",
        )
        source = await self.session.get(SourceMessage, source_id)
        if source is not None and (
            source.organization_id != principal.organization_id
            or source.owner_id != principal.user_id
        ):
            raise CalendarIntegrationError("Calendar source ownership mismatch.")
        if existing is not None and existing.content_hash != content_hash:
            await self.session.execute(
                delete(AnalysisResult).where(AnalysisResult.source_message_id == source_id)
            )
        detail = SourceDetail(
            source_id=source_id,
            tenant_id=principal.organization_id,
            owner_id=principal.user_id,
            external_id=event.occurrence_id,
            source_type=_PROVIDER,
            title=event.summary,
            content=_event_content(event),
            source_timestamp=event.start_at,
            source_url=None,
            data_origin=self.client.data_origin,
        )
        if source is None:
            source = SourceMessage(
                id=source_id,
                organization_id=principal.organization_id,
                owner_id=principal.user_id,
                connection_id=collection.connection_id,
                external_id=event.occurrence_id,
                source_type=_PROVIDER,
                title=detail.title,
                content=detail.content,
                source_timestamp=detail.source_timestamp,
                source_url=None,
                data_origin=detail.data_origin.value,
            )
            self.session.add(source)
        else:
            source.title = detail.title
            source.content = detail.content
            source.source_timestamp = detail.source_timestamp
            source.connection_id = collection.connection_id
            source.data_origin = detail.data_origin.value
        await self.session.flush()
        analysis_count = 0
        if workflow is not None:
            result = await workflow.run_source(detail, principal)
            analysis_count = 0 if result.idempotent_replay else 1
        values = {
            "uid": event.uid,
            "resource_href": event.resource_href,
            "etag": event.etag,
            "content_hash": content_hash,
            "summary": event.summary,
            "description": event.description,
            "location": event.location,
            "start_at": event.start_at,
            "end_at": event.end_at,
            "time_zone": event.time_zone,
            "all_day": event.all_day,
            "status": event.status,
            "recurrence_rule": event.recurrence_rule,
            "sequence": event.sequence,
            "last_modified": event.last_modified,
            "source_message_id": source_id,
        }
        if existing is None:
            self.session.add(
                CalendarEventRecord(
                    id=uuid4(),
                    organization_id=principal.organization_id,
                    owner_id=principal.user_id,
                    calendar_id=collection.id,
                    occurrence_id=event.occurrence_id,
                    **values,
                )
            )
            return "imported", analysis_count
        for key, value in values.items():
            setattr(existing, key, value)
        return "updated", analysis_count

    async def _delete_event(self, record: CalendarEventRecord) -> None:
        source_id = record.source_message_id
        await self.session.delete(record)
        await self.session.flush()
        if source_id is not None:
            source = await self.session.get(SourceMessage, source_id)
            if source is not None:
                await self.session.delete(source)

    async def _event_by_occurrence(
        self,
        collection: CalendarCollection,
        occurrence_id: str,
    ) -> CalendarEventRecord | None:
        return (
            await self.session.execute(
                select(CalendarEventRecord).where(
                    CalendarEventRecord.calendar_id == collection.id,
                    CalendarEventRecord.occurrence_id == occurrence_id,
                )
            )
        ).scalar_one_or_none()

    async def revoke(self, principal: Principal) -> None:
        await run_owner_integration_lock(
            self.session,
            principal,
            _PROVIDER,
            lambda: self._revoke(principal),
        )

    async def _revoke(self, principal: Principal) -> None:
        connection = await self._connection(principal)
        if connection is None:
            return
        credential = await self._credential(connection)
        if credential is not None:
            await self.session.delete(credential)
        for collection in await self._collections(connection):
            collection.selected = False
            collection.sync_token = None
        connection.provider_account_id = None
        connection.status = IntegrationState.NOT_CONFIGURED.value
        connection.last_sync_at = None
        connection.detail = _DETAIL_REVOKED
        await self.session.commit()

    async def events(
        self,
        principal: Principal,
        start: datetime,
        end: datetime,
    ) -> CalendarEventsResponse:
        if start >= end:
            raise CalendarIntegrationError("Calendar range is invalid.")
        rows = (
            await self.session.execute(
                select(CalendarEventRecord, CalendarCollection)
                .join(CalendarCollection, CalendarEventRecord.calendar_id == CalendarCollection.id)
                .where(
                    CalendarEventRecord.organization_id == principal.organization_id,
                    CalendarEventRecord.owner_id == principal.user_id,
                    CalendarEventRecord.start_at < end,
                    or_(
                        CalendarEventRecord.end_at > start,
                        and_(
                            CalendarEventRecord.end_at == CalendarEventRecord.start_at,
                            CalendarEventRecord.start_at >= start,
                        ),
                    ),
                    CalendarEventRecord.status != "CANCELLED",
                )
                .order_by(CalendarEventRecord.start_at, CalendarEventRecord.end_at)
            )
        ).all()
        source_ids = [record.source_message_id for record, _ in rows if record.source_message_id]
        analysis_rows = (
            (
                await self.session.execute(
                    select(AnalysisResult).where(
                        AnalysisResult.source_message_id.in_(source_ids),
                        AnalysisResult.organization_id == principal.organization_id,
                        AnalysisResult.owner_id == principal.user_id,
                    )
                )
            )
            .scalars()
            .all()
            if source_ids
            else []
        )
        analyses = {analysis.source_message_id: analysis for analysis in analysis_rows}
        conflicts: dict[UUID, list[UUID]] = {record.id: [] for record, _ in rows}
        for index, (left, _) in enumerate(rows):
            for right, _ in rows[index + 1 :]:
                if left.start_at < right.end_at and left.end_at > right.start_at:
                    conflicts[left.id].append(right.id)
                    conflicts[right.id].append(left.id)
        daily: dict[date, tuple[int, int]] = {}
        for record, _ in rows:
            try:
                zone = ZoneInfo(record.time_zone)
            except ZoneInfoNotFoundError:
                zone = UTC
            local_date = record.start_at.astimezone(zone).date()
            count, minutes = daily.get(local_date, (0, 0))
            duration = max(0, int((record.end_at - record.start_at).total_seconds() // 60))
            daily[local_date] = (count + 1, minutes + duration)
        now = datetime.now(UTC)
        deadline_ids = [
            record.id
            for record, _ in rows
            if _deadline_candidate(record.summary)
            and now <= record.start_at <= now + timedelta(hours=72)
        ]
        conflict_count = sum(len(value) for value in conflicts.values()) // 2
        total_minutes = sum(value[1] for value in daily.values())
        schedule_summary = (
            f"Событий: {len(rows)}; занято {total_minutes} мин.; "
            f"конфликтов: {conflict_count}; ближайших дедлайнов: {len(deadline_ids)}."
            if rows
            else "Нет событий."
        )
        return CalendarEventsResponse(
            events=[
                CalendarEventView(
                    event_id=record.id,
                    calendar_id=collection.calendar_id,
                    uid=record.uid,
                    occurrence_id=record.occurrence_id,
                    summary=record.summary,
                    description=record.description,
                    location=record.location,
                    start_at=record.start_at,
                    end_at=record.end_at,
                    time_zone=record.time_zone,
                    all_day=record.all_day,
                    status=record.status,
                    conflict_event_ids=conflicts[record.id],
                    source_id=record.source_message_id,
                    score=(
                        analyses[record.source_message_id].score
                        if record.source_message_id in analyses
                        else None
                    ),
                    ai_summary=(
                        analyses[record.source_message_id].summary
                        if record.source_message_id in analyses
                        else None
                    ),
                    importance_reason=(
                        analyses[record.source_message_id].importance_reason
                        if record.source_message_id in analyses
                        else None
                    ),
                    next_step=(
                        analyses[record.source_message_id].next_step
                        if record.source_message_id in analyses
                        else None
                    ),
                )
                for record, collection in rows
            ],
            daily_load=[
                DailyCalendarLoad(date=day, event_count=value[0], total_minutes=value[1])
                for day, value in sorted(daily.items())
            ],
            schedule_summary=schedule_summary,
            deadline_event_ids=deadline_ids,
        )

    async def _connection(self, principal: Principal) -> Connection | None:
        return (
            await self.session.execute(
                select(Connection).where(
                    Connection.organization_id == principal.organization_id,
                    Connection.owner_id == principal.user_id,
                    Connection.provider == _PROVIDER,
                )
            )
        ).scalar_one_or_none()

    async def _credential(self, connection: Connection) -> IntegrationCredential | None:
        return (
            await self.session.execute(
                select(IntegrationCredential).where(
                    IntegrationCredential.connection_id == connection.id
                )
            )
        ).scalar_one_or_none()

    async def _collections(self, connection: Connection) -> list[CalendarCollection]:
        return list(
            (
                await self.session.execute(
                    select(CalendarCollection)
                    .where(CalendarCollection.connection_id == connection.id)
                    .order_by(CalendarCollection.name)
                )
            )
            .scalars()
            .all()
        )

    async def _record_failure(
        self,
        connection: Connection,
        detail: str,
        status: IntegrationState = IntegrationState.DEGRADED,
    ) -> None:
        connection.status = status.value
        connection.detail = detail
        await self.session.commit()

    async def _delete_connection_data(self, connection: Connection) -> None:
        collections = await self._collections(connection)
        for collection in collections:
            events = (
                (
                    await self.session.execute(
                        select(CalendarEventRecord).where(
                            CalendarEventRecord.calendar_id == collection.id
                        )
                    )
                )
                .scalars()
                .all()
            )
            for event in events:
                await self._delete_event(event)
            await self.session.delete(collection)
        state = await self.session.get(CalendarSyncState, connection.id)
        if state is not None:
            await self.session.delete(state)
        await self.session.flush()


def _integration_status(
    connection: Connection,
    credentials_configured: bool,
) -> IntegrationStatus:
    return IntegrationStatus(
        integration_id=connection.id,
        provider=connection.provider,
        status=IntegrationState(connection.status),
        last_sync_at=connection.last_sync_at,
        detail=connection.detail,
        data_origin=DataOrigin(connection.data_origin),
        credentials_configured=credentials_configured,
    )


def _collection_view(collection: CalendarCollection) -> CalendarCollectionView:
    return CalendarCollectionView(
        calendar_id=collection.calendar_id,
        name=collection.name,
        color=collection.color,
        selected=collection.selected,
    )


def _collection_info(collection: CalendarCollection) -> CalendarInfo:
    return CalendarInfo(
        calendar_id=collection.calendar_id,
        href=collection.href,
        name=collection.name,
        color=collection.color,
        sync_token=collection.sync_token,
    )


def _event_content_hash(event: CalendarEvent) -> str:
    payload = {
        "summary": event.summary,
        "description": event.description,
        "location": event.location,
        "start_at": event.start_at.isoformat(),
        "end_at": event.end_at.isoformat(),
        "time_zone": event.time_zone,
        "all_day": event.all_day,
        "status": event.status,
        "recurrence_rule": event.recurrence_rule,
        "sequence": event.sequence,
        "recurrence_id": event.recurrence_id,
    }
    serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def _event_content(event: CalendarEvent) -> str:
    parts = [event.description or "", f"Начало: {event.start_at.isoformat()}"]
    parts.append(f"Окончание: {event.end_at.isoformat()}")
    parts.append(f"Часовой пояс: {event.time_zone}")
    if event.location:
        parts.append(f"Место: {event.location}")
    return "\n".join(part for part in parts if part)


def _deadline_candidate(summary: str) -> bool:
    normalized = summary.casefold()
    return any(
        marker in normalized
        for marker in ("дедлайн", "срок", "сдать", "deadline", "отчет", "report")
    )

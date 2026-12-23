from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import UUID, uuid5

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.database.models import (
    AIRequest,
    AnalysisResult,
    Connection,
    IntegrationCredential,
    SourceMessage,
)
from copilot_api.schemas.common import DataOrigin, IntegrationState
from copilot_api.schemas.dashboard import (
    AttentionItem,
    Digest,
    IntegrationStatus,
    SourceDetail,
)

if TYPE_CHECKING:
    from copilot_api.infrastructure.semantic.hooks import SemanticIndexHooks


class PostgresDashboardRepository:
    def __init__(
        self, session: AsyncSession, semantic_hooks: "SemanticIndexHooks | None" = None
    ) -> None:
        self.session = session
        self.semantic_hooks = semantic_hooks

    async def get_current_digest(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> Digest:
        analysis_query = (
            select(AnalysisResult, SourceMessage)
            .join(SourceMessage, AnalysisResult.source_message_id == SourceMessage.id)
            .where(
                AnalysisResult.organization_id == organization_id,
                AnalysisResult.owner_id == owner_id,
                SourceMessage.organization_id == organization_id,
                SourceMessage.owner_id == owner_id,
            )
            .order_by(
                func.coalesce(SourceMessage.manual_score, AnalysisResult.score).desc(),
                AnalysisResult.created_at.desc(),
            )
        )
        rows = (await self.session.execute(analysis_query)).all()
        items = [
            AttentionItem(
                item_id=analysis.id,
                tenant_id=analysis.organization_id,
                owner_id=analysis.owner_id,
                source_id=source.id,
                source_type=source.source_type,
                source_title=source.title,
                score=analysis.score if source.manual_score is None else source.manual_score,
                hidden=source.hidden,
                manual_score=source.manual_score,
                summary=analysis.summary,
                importance_reason=analysis.importance_reason,
                next_step=analysis.next_step,
                deadline_at=analysis.deadline_at,
                deadline_text=analysis.deadline_text,
                deadline_timezone=analysis.deadline_timezone,
                source_timestamp=source.source_timestamp,
                data_origin=(
                    DataOrigin.DEMO
                    if DataOrigin(source.data_origin) is DataOrigin.DEMO
                    else DataOrigin(analysis.data_origin)
                ),
            )
            for analysis, source in rows
        ]
        integrations = await self.list_integrations(organization_id, owner_id)
        origins = [item.data_origin for item in items]
        origins.extend(integration.data_origin for integration in integrations)
        return Digest(
            digest_id=uuid5(
                UUID("44444444-4444-4444-8444-444444444444"),
                f"{organization_id}:{owner_id}",
            ),
            generated_at=datetime.now(UTC),
            attention_items=items,
            integrations=integrations,
            data_origin=(
                DataOrigin.DEMO
                if any(origin is DataOrigin.DEMO for origin in origins)
                else DataOrigin.LIVE
            ),
        )

    async def list_integrations(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> list[IntegrationStatus]:
        query = (
            select(Connection, IntegrationCredential.id.is_not(None))
            .outerjoin(
                IntegrationCredential,
                IntegrationCredential.connection_id == Connection.id,
            )
            .where(
                Connection.organization_id == organization_id,
                Connection.owner_id == owner_id,
            )
            .order_by(Connection.provider)
        )
        rows = (await self.session.execute(query)).all()
        return [
            IntegrationStatus(
                integration_id=connection.id,
                folders=connection.mail_options.get(
                    "folders", [connection.folder] if connection.folder else []
                ),
                provider=connection.provider,
                status=IntegrationState(connection.status),
                last_sync_at=connection.last_sync_at,
                detail=connection.detail,
                data_origin=DataOrigin(connection.data_origin),
                credentials_configured=credentials_configured,
            )
            for connection, credentials_configured in rows
        ]

    async def get_source_by_id(
        self,
        source_id: UUID,
        organization_id: UUID,
        owner_id: UUID,
    ) -> SourceDetail | None:
        query = select(SourceMessage).where(
            SourceMessage.id == source_id,
            SourceMessage.organization_id == organization_id,
            SourceMessage.owner_id == owner_id,
        )
        source = (await self.session.execute(query)).scalar_one_or_none()
        return self._to_source_detail(source) if source is not None else None

    async def record_source_message(self, source: SourceDetail) -> SourceDetail:
        statement = (
            insert(SourceMessage)
            .values(
                id=source.source_id,
                organization_id=source.tenant_id,
                owner_id=source.owner_id,
                external_id=source.external_id,
                source_type=source.source_type,
                title=source.title,
                content=source.content,
                source_timestamp=source.source_timestamp,
                source_url=str(source.source_url) if source.source_url else None,
                data_origin=source.data_origin.value,
            )
            .on_conflict_do_nothing(constraint="uq_source_messages_owner_external")
            .returning(SourceMessage.id)
        )
        inserted_id = (await self.session.execute(statement)).scalar_one_or_none()
        if inserted_id is None:
            existing = (
                await self.session.execute(
                    select(SourceMessage).where(
                        SourceMessage.organization_id == source.tenant_id,
                        SourceMessage.owner_id == source.owner_id,
                        SourceMessage.source_type == source.source_type,
                        SourceMessage.external_id == source.external_id,
                    )
                )
            ).scalar_one()
            # Replaying a known synthetic fixture must never upgrade its provenance to LIVE.
            if source.data_origin is DataOrigin.DEMO:
                existing.data_origin = DataOrigin.DEMO.value
            if self.semantic_hooks is not None:
                await self.semantic_hooks.source_upsert(
                    self.session,
                    source.tenant_id,
                    source.owner_id,
                    existing.id,
                )
            await self.session.commit()
            return self._to_source_detail(existing)
        if self.semantic_hooks is not None:
            await self.semantic_hooks.source_upsert(
                self.session,
                source.tenant_id,
                source.owner_id,
                inserted_id,
            )
        await self.session.commit()
        stored = await self.session.get(SourceMessage, inserted_id)
        if stored is None:
            raise RuntimeError("Inserted source message could not be loaded.")
        return self._to_source_detail(stored)

    async def get_analysis_result(
        self,
        source_id: UUID,
        organization_id: UUID,
        owner_id: UUID,
    ) -> AttentionItem | None:
        query = (
            select(AnalysisResult, SourceMessage)
            .join(SourceMessage, AnalysisResult.source_message_id == SourceMessage.id)
            .where(
                AnalysisResult.source_message_id == source_id,
                AnalysisResult.organization_id == organization_id,
                AnalysisResult.owner_id == owner_id,
                SourceMessage.organization_id == organization_id,
                SourceMessage.owner_id == owner_id,
            )
        )
        row = (await self.session.execute(query)).one_or_none()
        if row is None:
            return None
        analysis, source = row
        return self._to_attention_item(analysis, source)

    async def record_analysis_result(
        self,
        analysis: AttentionItem,
        model_name: str,
    ) -> AttentionItem:
        statement = (
            insert(AnalysisResult)
            .values(
                id=analysis.item_id,
                organization_id=analysis.tenant_id,
                owner_id=analysis.owner_id,
                source_message_id=analysis.source_id,
                score=analysis.score,
                summary=analysis.summary,
                importance_reason=analysis.importance_reason,
                next_step=analysis.next_step,
                deadline_at=analysis.deadline_at,
                deadline_text=analysis.deadline_text,
                deadline_timezone=analysis.deadline_timezone,
                model=model_name,
                data_origin=analysis.data_origin.value,
            )
            .on_conflict_do_nothing(constraint="uq_analysis_results_source_message_id")
        )
        await self.session.execute(statement)
        await self.session.commit()
        stored = await self.get_analysis_result(
            analysis.source_id,
            analysis.tenant_id,
            analysis.owner_id,
        )
        if stored is None:
            raise RuntimeError("Stored analysis result could not be loaded.")
        return stored

    async def consume_ai_request(
        self,
        organization_id: UUID,
        owner_id: UUID,
        per_minute_limit: int,
        daily_limit: int,
    ) -> None:
        import os

        org_limit = int(os.environ.get("COPILOT_ORG_DAILY_LIMIT", "0"))
        if org_limit > 0:
            await self.session.execute(
                text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": str(organization_id)}
            )
            used = await self.session.scalar(
                select(func.count())
                .select_from(AIRequest)
                .where(
                    AIRequest.organization_id == organization_id,
                    AIRequest.created_at
                    >= datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0),
                )
            )
            if used >= org_limit:
                await self.session.rollback()
                raise AIRequestLimitError("Organization budget exceeded.")
        lock_key = f"{organization_id}:{owner_id}"
        await self.session.execute(
            text("SELECT pg_advisory_xact_lock(hashtext(:key))"),
            {"key": lock_key},
        )
        now = datetime.now(UTC)
        filters = (
            AIRequest.organization_id == organization_id,
            AIRequest.owner_id == owner_id,
        )
        minute_count = (
            await self.session.execute(
                select(func.count())
                .select_from(AIRequest)
                .where(*filters, AIRequest.created_at >= now - timedelta(seconds=60))
            )
        ).scalar_one()
        daily_count = (
            await self.session.execute(
                select(func.count())
                .select_from(AIRequest)
                .where(
                    *filters,
                    AIRequest.created_at >= now.replace(hour=0, minute=0, second=0, microsecond=0),
                )
            )
        ).scalar_one()
        if minute_count >= per_minute_limit or daily_count >= daily_limit:
            await self.session.rollback()
            raise AIRequestLimitError("AI request budget exceeded.")
        self.session.add(
            AIRequest(
                organization_id=organization_id,
                owner_id=owner_id,
                created_at=now,
            )
        )
        await self.session.commit()

    @staticmethod
    def _to_attention_item(
        analysis: AnalysisResult,
        source: SourceMessage,
    ) -> AttentionItem:
        return AttentionItem(
            item_id=analysis.id,
            tenant_id=analysis.organization_id,
            owner_id=analysis.owner_id,
            source_id=source.id,
            source_type=source.source_type,
            source_title=source.title,
            score=analysis.score if source.manual_score is None else source.manual_score,
            hidden=source.hidden,
            manual_score=source.manual_score,
            summary=analysis.summary,
            importance_reason=analysis.importance_reason,
            next_step=analysis.next_step,
            deadline_at=analysis.deadline_at,
            deadline_text=analysis.deadline_text,
            deadline_timezone=analysis.deadline_timezone,
            source_timestamp=source.source_timestamp,
            data_origin=(
                DataOrigin.DEMO
                if DataOrigin(source.data_origin) is DataOrigin.DEMO
                else DataOrigin(analysis.data_origin)
            ),
        )

    @staticmethod
    def _to_source_detail(source: SourceMessage) -> SourceDetail:
        return SourceDetail(
            source_id=source.id,
            tenant_id=source.organization_id,
            owner_id=source.owner_id,
            external_id=source.external_id,
            source_type=source.source_type,
            title=source.title,
            content=source.content,
            source_timestamp=source.source_timestamp,
            source_url=source.source_url,
            data_origin=DataOrigin(source.data_origin),
        )


class AIRequestLimitError(Exception):
    pass

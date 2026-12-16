from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from copilot_api.core.config import Settings
from copilot_api.infrastructure.semantic.conversations import ConversationNotFoundError
from copilot_api.infrastructure.semantic.models import ConversationMessageRecord, ConversationRecord
from copilot_api.schemas.assistant import (
    Conversation,
    ConversationMessage,
    ConversationSummary,
)


class PostgresConversationRepository:
    def __init__(
        self,
        session_factory: async_sessionmaker,
        settings: Settings,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.session_factory = session_factory
        self.settings = settings
        self._clock = clock or (lambda: datetime.now(UTC))

    async def get_or_create(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID | None,
    ) -> Conversation:
        now = self._clock()
        async with self.session_factory() as session:
            async with session.begin():
                if conversation_id is None:
                    count = (
                        await session.execute(
                            select(func.count())
                            .select_from(ConversationRecord)
                            .where(
                                ConversationRecord.organization_id == organization_id,
                                ConversationRecord.owner_id == owner_id,
                            )
                        )
                    ).scalar_one()
                    if count >= self.settings.assistant_max_conversations:
                        oldest = (
                            await session.execute(
                                select(ConversationRecord)
                                .where(
                                    ConversationRecord.organization_id == organization_id,
                                    ConversationRecord.owner_id == owner_id,
                                )
                                .order_by(ConversationRecord.updated_at)
                                .limit(1)
                            )
                        ).scalar_one()
                        await session.delete(oldest)
                    conversation = ConversationRecord(
                        organization_id=organization_id,
                        owner_id=owner_id,
                        created_at=now,
                        updated_at=now,
                        expires_at=now
                        + timedelta(seconds=self.settings.assistant_conversation_ttl_seconds),
                    )
                    session.add(conversation)
                    await session.flush()
                    conversation_id = conversation.conversation_id
                    return Conversation(
                        conversation_id=conversation_id,
                        organization_id=organization_id,
                        owner_id=owner_id,
                        created_at=now,
                        updated_at=now,
                    )
                conversation = (
                    await session.execute(
                        select(ConversationRecord).where(
                            ConversationRecord.conversation_id == conversation_id,
                            ConversationRecord.organization_id == organization_id,
                            ConversationRecord.owner_id == owner_id,
                            ConversationRecord.expires_at > now,
                        )
                    )
                ).scalar_one_or_none()
                if conversation is None:
                    raise ConversationNotFoundError("Conversation not found.")
                messages = (
                    (
                        await session.execute(
                            select(ConversationMessageRecord)
                            .where(
                                ConversationMessageRecord.conversation_id == conversation_id,
                                ConversationMessageRecord.organization_id == organization_id,
                                ConversationMessageRecord.owner_id == owner_id,
                            )
                            .order_by(
                                ConversationMessageRecord.created_at,
                                ConversationMessageRecord.message_id,
                            )
                        )
                    )
                    .scalars()
                    .all()
                )
                return Conversation(
                    conversation_id=conversation.conversation_id,
                    organization_id=conversation.organization_id,
                    owner_id=conversation.owner_id,
                    created_at=conversation.created_at,
                    updated_at=conversation.updated_at,
                    messages=[_message_model(message) for message in messages],
                )

    async def append(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID,
        message: ConversationMessage,
    ) -> None:
        async with self.session_factory() as session:
            async with session.begin():
                conversation = (
                    await session.execute(
                        select(ConversationRecord).where(
                            ConversationRecord.conversation_id == conversation_id,
                            ConversationRecord.organization_id == organization_id,
                            ConversationRecord.owner_id == owner_id,
                            ConversationRecord.expires_at > self._clock(),
                        )
                    )
                ).scalar_one_or_none()
                if conversation is None:
                    raise ConversationNotFoundError("Conversation not found.")
                session.add(
                    ConversationMessageRecord(
                        message_id=message.message_id,
                        conversation_id=conversation_id,
                        organization_id=organization_id,
                        owner_id=owner_id,
                        role=message.role,
                        content=message.content,
                        citations=[
                            citation.model_dump(mode="json") for citation in message.citations
                        ],
                        created_at=message.created_at,
                    )
                )
                conversation.updated_at = message.created_at
                conversation.expires_at = message.created_at + timedelta(
                    seconds=self.settings.assistant_conversation_ttl_seconds
                )
                outdated = (
                    select(ConversationMessageRecord.message_id)
                    .where(
                        ConversationMessageRecord.conversation_id == conversation_id,
                        ConversationMessageRecord.organization_id == organization_id,
                        ConversationMessageRecord.owner_id == owner_id,
                    )
                    .order_by(
                        ConversationMessageRecord.created_at.desc(),
                        ConversationMessageRecord.message_id.desc(),
                    )
                    .offset(self.settings.assistant_max_messages_per_conversation)
                )
                await session.execute(
                    delete(ConversationMessageRecord).where(
                        ConversationMessageRecord.message_id.in_(outdated)
                    )
                )

    async def list_conversations(
        self,
        organization_id: UUID,
        owner_id: UUID,
        limit: int = 50,
    ) -> list[ConversationSummary]:
        now = self._clock()
        message_count = (
            select(func.count(ConversationMessageRecord.message_id))
            .where(ConversationMessageRecord.conversation_id == ConversationRecord.conversation_id)
            .scalar_subquery()
        )
        preview = (
            select(ConversationMessageRecord.content)
            .where(
                ConversationMessageRecord.conversation_id == ConversationRecord.conversation_id,
                ConversationMessageRecord.role == "user",
            )
            .order_by(ConversationMessageRecord.created_at, ConversationMessageRecord.message_id)
            .limit(1)
            .scalar_subquery()
        )
        async with self.session_factory() as session:
            rows = (
                await session.execute(
                    select(ConversationRecord, message_count, preview)
                    .where(
                        ConversationRecord.organization_id == organization_id,
                        ConversationRecord.owner_id == owner_id,
                        ConversationRecord.expires_at > now,
                    )
                    .order_by(ConversationRecord.updated_at.desc())
                    .limit(limit)
                )
            ).all()
            return [
                ConversationSummary(
                    conversation_id=record.conversation_id,
                    created_at=record.created_at,
                    updated_at=record.updated_at,
                    message_count=count,
                    preview=(text or "")[:200],
                )
                for record, count, text in rows
            ]

    async def delete(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID,
    ) -> None:
        async with self.session_factory() as session, session.begin():
            result = await session.execute(
                delete(ConversationRecord).where(
                    ConversationRecord.conversation_id == conversation_id,
                    ConversationRecord.organization_id == organization_id,
                    ConversationRecord.owner_id == owner_id,
                )
            )
            if result.rowcount != 1:
                raise ConversationNotFoundError("Conversation not found.")


def _message_model(message: ConversationMessageRecord) -> ConversationMessage:
    return ConversationMessage(
        message_id=message.message_id,
        role=message.role,
        content=message.content,
        created_at=message.created_at,
        citations=message.citations,
    )

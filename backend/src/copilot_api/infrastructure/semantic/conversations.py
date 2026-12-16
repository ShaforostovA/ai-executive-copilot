from collections.abc import Callable
from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from copilot_api.schemas.assistant import Conversation, ConversationMessage, ConversationSummary


class ConversationNotFoundError(Exception):
    pass


class ConversationRepository(Protocol):
    async def get_or_create(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID | None,
    ) -> Conversation:
        pass

    async def list_conversations(
        self,
        organization_id: UUID,
        owner_id: UUID,
        limit: int = 50,
    ) -> list[ConversationSummary]:
        pass

    async def delete(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID,
    ) -> None:
        pass


class InMemoryConversationRepository:
    def __init__(
        self,
        max_conversations: int = 100,
        max_messages_per_conversation: int = 50,
        ttl_seconds: int = 86400,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if max_conversations < 1 or max_messages_per_conversation < 2 or ttl_seconds < 1:
            raise ValueError("Invalid in-memory conversation limits")
        self.max_conversations = max_conversations
        self.max_messages_per_conversation = max_messages_per_conversation
        self.ttl_seconds = ttl_seconds
        self._clock = clock or (lambda: datetime.now(UTC))
        self.conversations: dict[UUID, Conversation] = {}

    async def get_or_create(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID | None,
    ) -> Conversation:
        self._purge_expired()
        if conversation_id is None:
            if len(self.conversations) >= self.max_conversations:
                oldest = min(
                    self.conversations.values(),
                    key=lambda conversation: conversation.updated_at,
                )
                del self.conversations[oldest.conversation_id]
            now = self._clock()
            conversation = Conversation(
                conversation_id=uuid4(),
                organization_id=organization_id,
                owner_id=owner_id,
                created_at=now,
                updated_at=now,
            )
            self.conversations[conversation.conversation_id] = conversation
            return conversation.model_copy(deep=True)
        conversation = self.conversations.get(conversation_id)
        if (
            conversation is None
            or conversation.organization_id != organization_id
            or conversation.owner_id != owner_id
        ):
            raise ConversationNotFoundError("Conversation not found.")
        return conversation.model_copy(deep=True)

    async def append(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID,
        message: ConversationMessage,
    ) -> None:
        self._purge_expired()
        conversation = self.conversations.get(conversation_id)
        if (
            conversation is None
            or conversation.organization_id != organization_id
            or conversation.owner_id != owner_id
        ):
            raise ConversationNotFoundError("Conversation not found.")
        conversation.messages.append(message.model_copy(deep=True))
        conversation.messages = conversation.messages[-self.max_messages_per_conversation :]
        conversation.updated_at = message.created_at

    async def list_conversations(
        self,
        organization_id: UUID,
        owner_id: UUID,
        limit: int = 50,
    ) -> list[ConversationSummary]:
        self._purge_expired()
        conversations = sorted(
            (
                conversation
                for conversation in self.conversations.values()
                if conversation.organization_id == organization_id
                and conversation.owner_id == owner_id
            ),
            key=lambda conversation: conversation.updated_at,
            reverse=True,
        )
        return [_conversation_summary(conversation) for conversation in conversations[:limit]]

    async def delete(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID,
    ) -> None:
        self._purge_expired()
        conversation = self.conversations.get(conversation_id)
        if (
            conversation is None
            or conversation.organization_id != organization_id
            or conversation.owner_id != owner_id
        ):
            raise ConversationNotFoundError("Conversation not found.")
        del self.conversations[conversation_id]

    def _purge_expired(self) -> None:
        now = self._clock()
        expired = [
            conversation_id
            for conversation_id, conversation in self.conversations.items()
            if (now - conversation.updated_at).total_seconds() >= self.ttl_seconds
        ]
        for conversation_id in expired:
            del self.conversations[conversation_id]


def _conversation_summary(conversation: Conversation) -> ConversationSummary:
    preview = next(
        (message.content for message in conversation.messages if message.role == "user"),
        "",
    )
    return ConversationSummary(
        conversation_id=conversation.conversation_id,
        created_at=conversation.created_at,
        updated_at=conversation.updated_at,
        message_count=len(conversation.messages),
        preview=preview[:200],
    )

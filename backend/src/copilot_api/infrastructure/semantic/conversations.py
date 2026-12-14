from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from copilot_api.schemas.assistant import Conversation, ConversationMessage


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

    async def append(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID,
        message: ConversationMessage,
    ) -> None:
        pass


class InMemoryConversationRepository:
    def __init__(self) -> None:
        self.conversations: dict[UUID, Conversation] = {}

    async def get_or_create(
        self,
        organization_id: UUID,
        owner_id: UUID,
        conversation_id: UUID | None,
    ) -> Conversation:
        if conversation_id is None:
            now = datetime.now(UTC)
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
        conversation = self.conversations.get(conversation_id)
        if (
            conversation is None
            or conversation.organization_id != organization_id
            or conversation.owner_id != owner_id
        ):
            raise ConversationNotFoundError("Conversation not found.")
        conversation.messages.append(message.model_copy(deep=True))
        conversation.updated_at = message.created_at

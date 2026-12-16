from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query

from copilot_api.infrastructure.database.repository import AIRequestLimitError
from copilot_api.infrastructure.gigachat.errors import GigaChatError, GigaChatRateLimitError
from copilot_api.infrastructure.semantic.budget import EmbeddingBudgetExceeded
from copilot_api.infrastructure.semantic.conversations import ConversationNotFoundError
from copilot_api.infrastructure.semantic.qdrant import VectorStoreError
from copilot_api.schemas.assistant import (
    AssistantChatRequest,
    AssistantChatResponse,
    Conversation,
    ConversationSummary,
)
from copilot_api.schemas.auth import Principal
from copilot_api.services.assistant import AssistantResponseError, AssistantService
from copilot_api.services.dependencies import get_assistant_service, get_current_principal

router = APIRouter(tags=["ai-assistant"])


@router.get("/assistant/conversations", response_model=list[ConversationSummary])
async def list_conversations(
    service: Annotated[AssistantService, Depends(get_assistant_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[ConversationSummary]:
    return await service.list_conversations(principal.organization_id, principal.user_id, limit)


@router.get("/assistant/conversations/{conversation_id}", response_model=Conversation)
async def get_conversation(
    conversation_id: UUID,
    service: Annotated[AssistantService, Depends(get_assistant_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> Conversation:
    try:
        return await service.get_conversation(
            principal.organization_id, principal.user_id, conversation_id
        )
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="Conversation not found.") from None


@router.delete("/assistant/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: UUID,
    service: Annotated[AssistantService, Depends(get_assistant_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> None:
    try:
        await service.delete_conversation(
            principal.organization_id, principal.user_id, conversation_id
        )
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="Conversation not found.") from None


@router.post("/assistant/chat", response_model=AssistantChatResponse)
async def chat_with_assistant(
    payload: AssistantChatRequest,
    service: Annotated[AssistantService, Depends(get_assistant_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> AssistantChatResponse:
    try:
        return await service.chat(
            principal.organization_id,
            principal.user_id,
            payload.question,
            payload.conversation_id,
            {source_type.value for source_type in payload.source_types},
            payload.limit,
        )
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="Conversation not found.") from None
    except EmbeddingBudgetExceeded:
        raise HTTPException(status_code=429, detail="Embedding request limit exceeded.") from None
    except AIRequestLimitError:
        raise HTTPException(status_code=429, detail="Assistant request limit exceeded.") from None
    except GigaChatRateLimitError:
        raise HTTPException(
            status_code=429, detail="Assistant provider rate limit exceeded."
        ) from None
    except (GigaChatError, VectorStoreError, AssistantResponseError):
        raise HTTPException(
            status_code=503,
            detail="Assistant provider could not produce a grounded response.",
        ) from None

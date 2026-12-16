from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from copilot_api.infrastructure.database.repository import AIRequestLimitError
from copilot_api.infrastructure.gigachat.errors import GigaChatError, GigaChatRateLimitError
from copilot_api.infrastructure.semantic.budget import EmbeddingBudgetExceeded
from copilot_api.infrastructure.semantic.conversations import ConversationNotFoundError
from copilot_api.infrastructure.semantic.qdrant import VectorStoreError
from copilot_api.schemas.assistant import AssistantChatRequest, AssistantChatResponse
from copilot_api.schemas.auth import Principal
from copilot_api.services.assistant import AssistantResponseError, AssistantService
from copilot_api.services.dependencies import get_assistant_service, get_current_principal

router = APIRouter(tags=["ai-assistant"])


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

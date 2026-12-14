from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException

from copilot_api.infrastructure.gigachat.errors import GigaChatError, GigaChatRateLimitError
from copilot_api.infrastructure.semantic.orchestration import SemanticIndexingService
from copilot_api.infrastructure.semantic.qdrant import VectorStoreError
from copilot_api.infrastructure.semantic.search import SemanticSearchService
from copilot_api.schemas.auth import Principal
from copilot_api.schemas.semantic import (
    SemanticIndexRequest,
    SemanticIndexResponse,
    SemanticSearchRequest,
    SemanticSearchResponse,
)
from copilot_api.services.dependencies import (
    get_current_principal,
    get_semantic_indexing_service,
    get_semantic_search_service,
)

router = APIRouter(tags=["semantic-search"])


@router.post("/semantic/index", response_model=SemanticIndexResponse)
async def index_semantic_sources(
    payload: SemanticIndexRequest,
    service: Annotated[SemanticIndexingService, Depends(get_semantic_indexing_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> SemanticIndexResponse:
    try:
        return await service.index(
            principal.organization_id,
            principal.user_id,
            payload.mode,
        )
    except GigaChatRateLimitError:
        raise HTTPException(status_code=429, detail="Embedding request limit exceeded.") from None
    except (GigaChatError, VectorStoreError):
        raise HTTPException(
            status_code=503,
            detail="Semantic provider is temporarily unavailable.",
        ) from None


@router.post("/semantic/search", response_model=SemanticSearchResponse)
async def search_semantic_sources(
    payload: SemanticSearchRequest,
    service: Annotated[SemanticSearchService, Depends(get_semantic_search_service)],
    principal: Annotated[Principal, Depends(get_current_principal)],
) -> SemanticSearchResponse:
    try:
        return await service.search_response(
            principal.organization_id,
            principal.user_id,
            payload.query,
            {source_type.value for source_type in payload.source_types},
            payload.limit,
        )
    except GigaChatRateLimitError:
        raise HTTPException(status_code=429, detail="Embedding request limit exceeded.") from None
    except (GigaChatError, VectorStoreError):
        raise HTTPException(
            status_code=503,
            detail="Semantic provider is temporarily unavailable.",
        ) from None

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from copilot_api.infrastructure.semantic.interfaces import SemanticDocument, make_index_key
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.infrastructure.semantic.sources import (
    SemanticSourceRepository,
    lexical_relevance_score,
    snippet_from_content,
)
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import SourceDetail
from copilot_api.schemas.semantic import SemanticSearchHit, SemanticSearchResponse


class VerifiedSemanticResult(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True)

    document: SemanticDocument
    source: SourceDetail
    score: float

    def to_hit(self) -> SemanticSearchHit:
        return SemanticSearchHit(
            source_id=self.source.source_id,
            source_type=self.document.source_type,
            title=self.source.title,
            snippet=snippet_from_content(self.document.content),
            score=self.score,
            source_timestamp=self.source.source_timestamp,
            source_url=self.source.source_url,
            segment_id=self.document.segment_id,
            start_time=self.document.start_time,
            end_time=self.document.end_time,
        )


class SemanticSearchService:
    def __init__(
        self,
        sources: SemanticSourceRepository,
        memory: SemanticMemoryService,
        data_origin: DataOrigin | None = None,
        min_score: float | None = None,
        local_fallback: bool = False,
    ) -> None:
        self.sources = sources
        self.memory = memory
        self.data_origin = data_origin
        self.min_score = min_score
        self.local_fallback = local_fallback

    async def search(
        self,
        organization_id: UUID,
        owner_id: UUID,
        query: str,
        source_types: set[str] | None = None,
        limit: int = 5,
    ) -> list[VerifiedSemanticResult]:
        candidates = await self.memory.search(
            organization_id,
            owner_id,
            query,
            source_types or set(),
            min(limit * 4, 50),
        )
        source_ids = set()
        for candidate in candidates:
            try:
                source_ids.add(UUID(candidate.source_id))
            except ValueError:
                continue
        snapshots = await self.sources.get_sources(organization_id, owner_id, source_ids)
        current_documents = {
            document.index_key: (snapshot.source, document)
            for snapshot in snapshots
            for document in snapshot.documents
        }
        verified = []
        stale_candidates = False
        for candidate in candidates:
            if self.min_score is not None and candidate.score < self.min_score:
                continue
            key = make_index_key(
                candidate.source_type,
                candidate.source_id,
                candidate.segment_id,
            )
            current = current_documents.get(key)
            if current is None:
                stale_candidates = True
                continue
            source, document = current
            if document.content_hash != candidate.content_hash:
                stale_candidates = True
                continue
            verified.append(
                VerifiedSemanticResult(
                    document=document,
                    source=source,
                    score=candidate.score,
                )
            )
            if len(verified) == limit:
                break
        if self.local_fallback and not stale_candidates:
            fallback = await self._local_fallback(
                organization_id,
                owner_id,
                query,
                source_types,
                limit,
            )
            merged = list(fallback)
            existing_keys = {result.document.index_key for result in merged}
            merged.extend(
                result for result in verified if result.document.index_key not in existing_keys
            )
            return merged[:limit]
        return verified

    async def _local_fallback(
        self,
        organization_id: UUID,
        owner_id: UUID,
        query: str,
        source_types: set[str] | None,
        limit: int,
    ) -> list[VerifiedSemanticResult]:
        snapshots = await self.sources.list_sources(organization_id, owner_id)
        candidates = []
        for snapshot in snapshots:
            for document in snapshot.documents:
                if source_types and document.source_type not in source_types:
                    continue
                score = lexical_relevance_score(
                    query,
                    document.source_type,
                    snapshot.source.title,
                    document.content,
                )
                if score > 0:
                    candidates.append(
                        VerifiedSemanticResult(
                            document=document,
                            source=snapshot.source,
                            score=score,
                        )
                    )
        candidates.sort(
            key=lambda result: (
                result.score,
                result.source.source_timestamp,
                result.source.source_id,
            ),
            reverse=True,
        )
        return candidates[:limit]

    async def search_response(
        self,
        organization_id: UUID,
        owner_id: UUID,
        query: str,
        source_types: set[str] | None = None,
        limit: int = 5,
    ) -> SemanticSearchResponse:
        results = await self.search(organization_id, owner_id, query, source_types, limit)
        origins = [result.source.data_origin for result in results]
        return SemanticSearchResponse(
            results=[result.to_hit() for result in results],
            data_origin=self.data_origin
            or (
                DataOrigin.DEMO
                if origins and all(origin is DataOrigin.DEMO for origin in origins)
                else DataOrigin.LIVE
            ),
        )

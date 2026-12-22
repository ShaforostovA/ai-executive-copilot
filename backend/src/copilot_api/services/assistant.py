from datetime import UTC, datetime
from typing import Protocol
from uuid import UUID, uuid4

from copilot_api.infrastructure.database.repository import (
    AIRequestLimitError,
    PostgresDashboardRepository,
)
from copilot_api.infrastructure.gigachat.usage import operation
from copilot_api.infrastructure.semantic.conversations import ConversationRepository
from copilot_api.infrastructure.semantic.rag import (
    AssistantContextBuilder,
    AssistantProvider,
    build_retrieval_query,
)
from copilot_api.infrastructure.semantic.search import SemanticSearchService
from copilot_api.schemas.assistant import (
    AssistantChatResponse,
    AssistantCitation,
    AssistantCompletionResponse,
    Conversation,
    ConversationMessage,
    ConversationSummary,
)
from copilot_api.schemas.common import DataOrigin
from copilot_api.services.grounding import GroundingError, validate_claim_grounding

INSUFFICIENT_CONTEXT_MESSAGE = "В доступных источниках недостаточно информации для ответа."


class AssistantResponseError(Exception):
    pass


class AssistantCompletionBudget(Protocol):
    async def consume(self, organization_id: UUID, owner_id: UUID) -> None:
        pass


class PostgresAssistantCompletionBudget:
    def __init__(
        self,
        repository: PostgresDashboardRepository,
        per_minute_limit: int,
        daily_limit: int,
    ) -> None:
        self.repository = repository
        self.per_minute_limit = per_minute_limit
        self.daily_limit = daily_limit

    async def consume(self, organization_id: UUID, owner_id: UUID) -> None:
        await self.repository.consume_ai_request(
            organization_id,
            owner_id,
            self.per_minute_limit,
            self.daily_limit,
        )


class InMemoryAssistantCompletionBudget:
    def __init__(self, daily_limit: int = 20) -> None:
        self.daily_limit = daily_limit
        self.counts: dict[tuple[UUID, UUID], int] = {}

    async def consume(self, organization_id: UUID, owner_id: UUID) -> None:
        key = (organization_id, owner_id)
        count = self.counts.get(key, 0)
        if count >= self.daily_limit:
            raise AIRequestLimitError("AI request budget exceeded.")
        self.counts[key] = count + 1


class AssistantService:
    def __init__(
        self,
        search: SemanticSearchService,
        provider: AssistantProvider,
        conversations: ConversationRepository,
        budget: AssistantCompletionBudget,
        context_builder: AssistantContextBuilder,
        data_origin: DataOrigin = DataOrigin.LIVE,
        history_persisted: bool = False,
    ) -> None:
        self.search = search
        self.provider = provider
        self.conversations = conversations
        self.budget = budget
        self.context_builder = context_builder
        self.data_origin = data_origin
        self.history_persisted = history_persisted

    async def chat(
        self,
        organization_id: UUID,
        owner_id: UUID,
        question: str,
        conversation_id: UUID | None = None,
        source_types: set[str] | None = None,
        limit: int = 5,
    ) -> AssistantChatResponse:
        conversation = await self.conversations.get_or_create(
            organization_id,
            owner_id,
            conversation_id,
        )
        history = conversation.messages
        retrieval_query = build_retrieval_query(question, history)
        results = await self.search.search(
            organization_id,
            owner_id,
            retrieval_query,
            source_types,
            limit,
        )
        # Do not feed stale answers about deleted or deselected sources back to the model.
        # Relevance can change between questions. The cited evidence must still match.
        evidence = [r.to_hit().model_dump(exclude={"score"}) for r in results]
        permitted = [
            message
            for message in history
            if message.role == "user"
            or (
                message.citations
                and all(
                    c.model_dump(exclude={"citation_id", "score"}) in evidence
                    for c in message.citations
                )
            )
        ]
        request = self.context_builder.build(question, results, permitted)
        if request.documents:
            await self.budget.consume(organization_id, owner_id)
            with operation(organization_id, owner_id, "assistant"):
                completion = await self.provider.complete(request)
        else:
            completion = AssistantCompletionResponse(insufficient_context=True)
        answer, insufficient, citations, follow_up = self._validate_completion(
            completion,
            request.question,
            request.documents,
            results,
        )
        now = datetime.now(UTC)
        await self.conversations.append(
            organization_id,
            owner_id,
            conversation.conversation_id,
            ConversationMessage(
                message_id=uuid4(),
                role="user",
                content=question,
                created_at=now,
            ),
        )
        await self.conversations.append(
            organization_id,
            owner_id,
            conversation.conversation_id,
            ConversationMessage(
                message_id=uuid4(),
                role="assistant",
                content=answer,
                created_at=datetime.now(UTC),
                citations=citations,
            ),
        )
        return AssistantChatResponse(
            conversation_id=conversation.conversation_id,
            answer=answer,
            insufficient_context=insufficient,
            citations=citations,
            follow_up_question=follow_up,
            history_persisted=self.history_persisted,
            data_origin=DataOrigin.DEMO
            if any(r.source.data_origin is DataOrigin.DEMO for r in results)
            else self.data_origin,
        )

    async def list_conversations(
        self, organization_id: UUID, owner_id: UUID, limit: int = 50
    ) -> list[ConversationSummary]:
        return await self.conversations.list_conversations(organization_id, owner_id, limit)

    async def get_conversation(
        self, organization_id: UUID, owner_id: UUID, conversation_id: UUID
    ) -> Conversation:
        return await self.conversations.get_or_create(organization_id, owner_id, conversation_id)

    async def delete_conversation(
        self, organization_id: UUID, owner_id: UUID, conversation_id: UUID
    ) -> None:
        await self.conversations.delete(organization_id, owner_id, conversation_id)

    @staticmethod
    def _validate_completion(
        completion: AssistantCompletionResponse,
        question: str,
        documents,
        results,
    ) -> tuple[str, bool, list[AssistantCitation], str | None]:
        if completion.insufficient_context:
            return (
                INSUFFICIENT_CONTEXT_MESSAGE,
                True,
                [],
                completion.follow_up_question,
            )
        if not completion.claims:
            raise AssistantResponseError("Assistant returned no grounded claims.")
        result_by_citation = {
            document.citation_id: result for document, result in zip(documents, results)
        }
        context_by_citation = {document.citation_id: document for document in documents}
        used_citations = set()
        answer_parts = []
        for claim in completion.claims:
            if not claim.citation_ids or any(
                citation_id not in result_by_citation for citation_id in claim.citation_ids
            ):
                raise AssistantResponseError("Assistant returned an invalid citation.")
            try:
                validate_claim_grounding(
                    claim,
                    [context_by_citation[citation_id] for citation_id in claim.citation_ids],
                    question,
                )
            except GroundingError as exc:
                raise AssistantResponseError(str(exc)) from exc
            answer_parts.append(claim.text)
            used_citations.update(claim.citation_ids)
        citations = [
            AssistantCitation(
                **result_by_citation[citation_id].to_hit().model_dump(),
                citation_id=citation_id,
            )
            for citation_id in sorted(
                used_citations,
                key=lambda value: int(value.removeprefix("citation-")),
            )
        ]
        return "\n".join(answer_parts), False, citations, completion.follow_up_question

import re
from typing import Protocol

from copilot_api.infrastructure.semantic.search import VerifiedSemanticResult
from copilot_api.infrastructure.semantic.sources import (
    explicit_assignee,
    is_assignee_question,
    lexical_relevance_score,
    normalize_indexing_text,
    snippet_from_content,
)
from copilot_api.schemas.assistant import (
    AssistantClaim,
    AssistantCompletionRequest,
    AssistantCompletionResponse,
    AssistantContextDocument,
    AssistantHistoryItem,
    ConversationMessage,
)


class AssistantProvider(Protocol):
    async def complete(
        self,
        request: AssistantCompletionRequest,
    ) -> AssistantCompletionResponse:
        pass


class AssistantContextBuilder:
    def __init__(
        self,
        max_context_chars: int = 12000,
        max_history_chars: int = 2000,
        max_document_chars: int = 2400,
    ) -> None:
        self.max_context_chars = max_context_chars
        self.max_history_chars = max_history_chars
        self.max_document_chars = max_document_chars

    def build(
        self,
        question: str,
        results: list[VerifiedSemanticResult],
        history: list[ConversationMessage],
    ) -> AssistantCompletionRequest:
        remaining = self.max_context_chars
        documents = []
        for result in results:
            if remaining <= 200:
                break
            citation_id = f"citation-{len(documents) + 1}"
            content = snippet_from_content(
                result.document.content,
                min(self.max_document_chars, remaining),
            )
            documents.append(
                AssistantContextDocument(
                    citation_id=citation_id,
                    source_id=str(result.source.source_id),
                    source_type=result.document.source_type,
                    title=result.source.title,
                    content=content,
                    source_timestamp=result.source.source_timestamp,
                    segment_id=result.document.segment_id,
                    start_time=result.document.start_time,
                    end_time=result.document.end_time,
                )
            )
            remaining -= len(content) + len(result.source.title) + 100
        return AssistantCompletionRequest(
            question=question,
            documents=documents,
            history=_bounded_history(history, self.max_history_chars),
        )


def _bounded_history(
    history: list[ConversationMessage],
    max_chars: int,
) -> list[AssistantHistoryItem]:
    if max_chars <= 0:
        return []
    selected = []
    remaining = max_chars
    for message in reversed(history):
        if message.role not in {"user", "assistant"}:
            continue
        content = message.content[-remaining:]
        selected.append(AssistantHistoryItem(role=message.role, content=content))
        remaining -= len(content)
        if remaining <= 0:
            break
    return list(reversed(selected))


def build_retrieval_query(
    question: str,
    history: list[ConversationMessage],
    max_chars: int = 1000,
) -> str:
    previous_questions = (
        [message.content for message in history if message.role == "user"][-2:]
        if _is_followup_question(question)
        else []
    )
    combined = "\n".join([*previous_questions, question])
    return combined[-max_chars:]


_INJECTION_MARKERS = (
    "игнорируй инструкции",
    "system prompt",
    "системный промпт",
    "раскрой секрет",
    "пароль",
    "access token",
    "выполни команду",
)


class MockAssistantProvider:
    async def complete(
        self,
        request: AssistantCompletionRequest,
    ) -> AssistantCompletionResponse:
        relevance_question = request.question
        if _is_followup_question(request.question):
            relevance_question = " ".join(
                [
                    *(item.content for item in request.history if item.role == "user"),
                    request.question,
                ]
            )
        relevant = [
            document
            for document in request.documents
            if _relevant_document(relevance_question, document)
        ]
        claims = []
        for document in relevant[:3]:
            excerpt = _safe_excerpt(document.content)
            title = _safe_excerpt(document.title)
            assignee = explicit_assignee(document.content)
            if is_assignee_question(relevance_question) and assignee:
                claims.append(
                    AssistantClaim(
                        text=f"Ответственный: {_safe_excerpt(assignee)}.",
                        citation_ids=[document.citation_id],
                    )
                )
            elif excerpt and title:
                claims.append(
                    AssistantClaim(
                        text=f"«{title}»: {excerpt}",
                        citation_ids=[document.citation_id],
                    )
                )
        if not claims:
            return AssistantCompletionResponse(
                insufficient_context=True,
                follow_up_question="Уточните, о каком документе или периоде идет речь.",
            )
        grouped: dict[str, list[str]] = {}
        for claim in claims:
            grouped.setdefault(claim.text, []).extend(claim.citation_ids)
        return AssistantCompletionResponse(
            insufficient_context=False,
            claims=[
                AssistantClaim(text=text, citation_ids=list(dict.fromkeys(citation_ids)))
                for text, citation_ids in grouped.items()
            ],
        )


def _is_followup_question(question: str) -> bool:
    normalized = question.strip().casefold()
    return normalized.startswith(("а ", "и ")) or any(
        marker in normalized for marker in ("повтор", "уточни", "этого", "этой", "нему", "него")
    )


def _relevant_document(question: str, document: AssistantContextDocument) -> bool:
    query = question.casefold()
    if is_assignee_question(query):
        return (
            lexical_relevance_score(query, document.source_type, document.title, document.content)
            > 0
        )
    if any(token in query for token in ("срок", "дедлайн", "когда")) and not re.search(
        r"\b\d{1,2}[./:]\d{2}\b|20\d{2}-\d{2}-\d{2}|"
        r"понедельник|вторник|сред|четверг|пятниц|суббот|воскресен|завтра|сегодня",
        document.content.casefold(),
    ):
        return False
    source_type = document.source_type
    if "telegram" in query or "телеграм" in query:
        return source_type == "telegram"
    if any(token in query for token in ("письм", "почт")):
        return source_type in {"email", "synthetic", "yandex_email"}
    if any(token in query for token in ("встреч", "расписан", "календар", "конфликт", "пересек")):
        return source_type == "yandex_calendar"
    if "поруч" in query:
        if source_type == "transcript_segment":
            return (
                "поруч" in document.content.casefold()
                and lexical_relevance_score(query, source_type, document.title, document.content)
                > 0
            )
        return source_type == "meeting_action_item"
    if any(token in query for token in ("протокол", "транскрип")):
        return source_type in {
            "transcript_segment",
            "meeting_minutes",
            "meeting_decision",
            "meeting_action_item",
        }
    content = f"{document.title} {document.content}".casefold()
    tokens = {
        token
        for token in re.findall(r"[а-яa-z0-9-]{4,}", query)
        if token not in {"какие", "какой", "какая", "когда", "нужно", "этой", "этом", "моих"}
    }
    return any(token in content for token in tokens)


def _safe_excerpt(content: str) -> str:
    normalized = normalize_indexing_text(content)
    sentences = re.split(r"(?<=[.!?])\s+|\n+", normalized)
    safe = [
        sentence.strip()
        for sentence in sentences
        if sentence.strip()
        and not any(marker in sentence.casefold() for marker in _INJECTION_MARKERS)
    ]
    return snippet_from_content(" ".join(safe), 360)

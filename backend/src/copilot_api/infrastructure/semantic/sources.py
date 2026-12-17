import hashlib
import json
import re
import unicodedata
from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel

from copilot_api.infrastructure.semantic.interfaces import SemanticDocument
from copilot_api.schemas.dashboard import SourceDetail

INDEXABLE_SOURCE_TYPES = frozenset(
    {
        "telegram",
        "email",
        "synthetic",
        "yandex_email",
        "yandex_calendar",
        "transcript_segment",
        "meeting_minutes",
        "meeting_decision",
        "meeting_action_item",
    }
)


class SemanticSourceSnapshot(BaseModel):
    source: SourceDetail
    created_at: datetime
    updated_at: datetime
    documents: list[SemanticDocument]


class SemanticSourceRepository(Protocol):
    async def list_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
    ) -> list[SemanticSourceSnapshot]:
        pass

    async def get_sources(
        self,
        organization_id: UUID,
        owner_id: UUID,
        source_ids: set[UUID],
    ) -> list[SemanticSourceSnapshot]:
        pass


def normalize_indexing_text(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).replace("\r\n", "\n").replace("\r", "\n")
    lines = [" ".join(line.split()) for line in normalized.split("\n")]
    return "\n".join(lines).strip()


def segment_indexing_text(text: str, max_chars: int = 1200, overlap_chars: int = 200) -> list[str]:
    if max_chars < 100 or overlap_chars < 0 or overlap_chars >= max_chars // 2:
        raise ValueError("Invalid semantic segmentation limits")
    if len(text) <= max_chars:
        return [text]
    segments = []
    start = 0
    while start < len(text):
        end = min(start + max_chars, len(text))
        if end < len(text):
            minimum = start + max_chars // 2
            boundaries = [
                text.rfind("\n\n", minimum, end),
                text.rfind(". ", minimum, end),
                text.rfind(" ", minimum, end),
            ]
            boundary = max(boundaries)
            if boundary >= minimum:
                end = boundary + (2 if text[boundary : boundary + 2] in {"\n\n", ". "} else 1)
        segment = text[start:end].strip()
        if segment:
            segments.append(segment)
        if end >= len(text):
            break
        next_start = max(start + 1, end - overlap_chars)
        while next_start < end and text[next_start].isspace():
            next_start += 1
        start = next_start
    return segments


def map_source_to_documents(
    source: SourceDetail,
    *,
    created_at: datetime,
    updated_at: datetime,
    max_segment_chars: int = 1200,
    overlap_chars: int = 200,
) -> list[SemanticDocument]:
    title = normalize_indexing_text(source.title)
    body = normalize_indexing_text(source.content)
    normalized = normalize_indexing_text(f"{title}\n\n{body}")
    if not normalized:
        return []
    segments = segment_indexing_text(normalized, max_segment_chars, overlap_chars)
    documents = []
    for index, content in enumerate(segments, start=1):
        segment_id = f"chunk-{index:06d}" if len(segments) > 1 else None
        metadata = {
            "title": title,
            "segment_index": index,
            "segment_count": len(segments),
        }
        documents.append(
            SemanticDocument(
                organization_id=source.tenant_id,
                owner_id=source.owner_id,
                source_id=str(source.source_id),
                source_type=source.source_type,
                content=content,
                content_hash=compute_content_hash(
                    source.source_type,
                    str(source.source_id),
                    segment_id,
                    content,
                    metadata,
                ),
                created_at=created_at,
                updated_at=updated_at,
                metadata=metadata,
                segment_id=segment_id,
            )
        )
    return documents


def compute_content_hash(
    source_type: str,
    source_id: str,
    segment_id: str | None,
    content: str,
    metadata: dict,
) -> str:
    canonical = json.dumps(
        {
            "schema_version": 1,
            "source_type": source_type,
            "source_id": source_id,
            "segment_id": segment_id,
            "content": content,
            "metadata": metadata,
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def snippet_from_content(content: str, max_chars: int = 320) -> str:
    normalized = normalize_indexing_text(content).replace("\n", " ")
    if len(normalized) <= max_chars:
        return normalized
    truncated = normalized[: max_chars + 1]
    boundary = truncated.rfind(" ", 0, max_chars)
    return f"{truncated[: boundary if boundary >= max_chars // 2 else max_chars].rstrip()}…"


def is_assignee_question(question: str) -> bool:
    query = question.casefold()
    return "кто" in query and any(token in query for token in ("ответствен", "отвеча", "исполн"))


def explicit_assignee(content: str) -> str | None:
    match = re.search(
        r"(?:^|\s)Ответственный:\s*(.*?)(?=\s+(?:Срок|Формулировка срока):|$)",
        content,
        re.IGNORECASE,
    )
    return match.group(1).strip() if match else None


def _assignee_subject_match(question: str, content: str) -> bool:
    intent_prefixes = ("ответствен", "отвеча", "исполн")
    query_tokens = {
        token[:5]
        for token in re.findall(r"[а-яa-z0-9-]{4,}", question.casefold().replace("ё", "е"))
        if not token.startswith(intent_prefixes)
    }
    if not query_tokens:
        return True
    content_tokens = {
        token[:5] for token in re.findall(r"[а-яa-z0-9-]{4,}", content.casefold().replace("ё", "е"))
    }
    return query_tokens <= content_tokens


def lexical_relevance_score(
    query: str,
    source_type: str,
    title: str,
    content: str,
) -> float:
    normalized_query = query.casefold()
    if is_assignee_question(normalized_query):
        return (
            1.0
            if source_type == "meeting_action_item"
            and explicit_assignee(content)
            and _assignee_subject_match(normalized_query, f"{title} {content}")
            else 0.0
        )
    if any(token in normalized_query for token in ("письм", "почт")):
        return 1.0 if source_type in {"email", "synthetic", "yandex_email"} else 0.0
    if any(
        token in normalized_query
        for token in ("встреч", "расписан", "календар", "конфликт", "пересек")
    ):
        return 1.0 if source_type == "yandex_calendar" else 0.0
    if "поруч" in normalized_query and source_type == "meeting_action_item":
        return 1.0
    tokens = {
        token
        for token in re.findall(r"[а-яa-z0-9-]{4,}", normalized_query)
        if token
        not in {
            "какие",
            "какой",
            "какая",
            "когда",
            "нужно",
            "этой",
            "этом",
            "моих",
            "требуют",
            "внимания",
        }
    }
    if not tokens:
        return 0.0
    normalized_content = f"{title} {content}".casefold()
    return sum(token in normalized_content for token in tokens) / len(tokens)

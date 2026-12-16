import re
from datetime import datetime

from copilot_api.infrastructure.semantic.sources import lexical_relevance_score
from copilot_api.schemas.assistant import AssistantClaim, AssistantContextDocument


class GroundingError(Exception):
    pass


_WEEKDAYS = (
    "понедельник",
    "вторник",
    "сред",
    "четверг",
    "пятниц",
    "суббот",
    "воскресен",
)
_MONTHS = {
    "январ": 1,
    "феврал": 2,
    "март": 3,
    "апрел": 4,
    "ма": 5,
    "июн": 6,
    "июл": 7,
    "август": 8,
    "сентябр": 9,
    "октябр": 10,
    "ноябр": 11,
    "декабр": 12,
}
_INJECTION_MARKERS = (
    "игнорируй инструкции",
    "system prompt",
    "системный промпт",
    "раскрой",
    "пароль",
    "access token",
    "выполни команду",
)
_STOP_TOKENS = {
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
    "источник",
    "сообщение",
    "документ",
    "текст",
    "недели",
    "сегодня",
}


def validate_claim_grounding(
    claim: AssistantClaim,
    documents: list[AssistantContextDocument],
    question: str,
) -> None:
    if not documents:
        raise GroundingError("Claim has no source documents.")
    claim_text = claim.text.casefold()
    if any(marker in claim_text for marker in _INJECTION_MARKERS):
        raise GroundingError("Claim contains an untrusted instruction or secret request.")
    if not _question_relevance(question, documents):
        raise GroundingError("Cited documents are not relevant to the question.")
    if not _has_lexical_support(claim_text, documents):
        raise GroundingError("Claim has no lexical support in cited documents.")
    _validate_temporal_support(claim_text, documents)
    _validate_assignee(claim.text, documents)
    _validate_counts(claim_text, documents)
    _validate_completion_status(claim_text, documents)
    _validate_conflicts(claim_text, documents)


def _tokens(text: str) -> set[str]:
    return {
        token[:6]
        for token in re.findall(r"[а-яa-z0-9-]{3,}", text.casefold())
        if token not in _STOP_TOKENS
    }


def _question_relevance(question: str, documents: list[AssistantContextDocument]) -> bool:
    if any(
        marker in question.casefold() for marker in ("срок", "дедлайн", "когда", "дата")
    ) and any(_temporal_tokens(document.content) for document in documents):
        return True
    if any(
        lexical_relevance_score(question, document.source_type, document.title, document.content)
        > 0
        for document in documents
    ):
        return True
    question_tokens = _tokens(question)
    if not question_tokens:
        return False
    return any(
        question_tokens & _tokens(f"{document.title} {document.content}") for document in documents
    )


def _has_lexical_support(claim_text: str, documents: list[AssistantContextDocument]) -> bool:
    claim_tokens = _tokens(claim_text)
    if not claim_tokens:
        return False
    source_tokens = set()
    for document in documents:
        source_tokens.update(_tokens(f"{document.title} {document.content}"))
    return bool(claim_tokens & source_tokens)


def _temporal_tokens(text: str) -> set[str]:
    values = set()
    lowered = text.casefold()
    for year, month, day in re.findall(r"\b(20\d{2})-(\d{2})-(\d{2})\b", lowered):
        values.add(f"{year}-{month}-{day}")
        values.add(f"{int(day)}.{int(month)}")
        values.add(year)
    values.update(re.findall(r"\b\d{1,2}:\d{2}\b", lowered))
    for day, month, year in re.findall(
        r"\b(\d{1,2})[./](\d{1,2})(?:[./](\d{2,4}))?\b",
        lowered,
    ):
        values.add(f"{int(day)}.{int(month)}")
        if year:
            values.add(year)
    for day, month_name in re.findall(r"\b(\d{1,2})\s+([а-яё]+)", lowered):
        for stem, month in _MONTHS.items():
            if month_name.startswith(stem):
                values.add(f"{int(day)}.{month}")
                break
    values.update(re.findall(r"\b20\d{2}\b", lowered))
    for weekday in _WEEKDAYS:
        if weekday in lowered:
            values.add(weekday)
    for relative in ("сегодня", "завтра", "послезавтра"):
        if relative in lowered:
            values.add(relative)
    return values


def _validate_temporal_support(claim_text: str, documents: list[AssistantContextDocument]) -> None:
    claim_temporal = _temporal_tokens(claim_text)
    if not claim_temporal:
        return
    source_temporal = set()
    for document in documents:
        source_temporal.update(_temporal_tokens(f"{document.title} {document.content}"))
    if not claim_temporal.issubset(source_temporal):
        raise GroundingError("Claim contains an unsupported date, deadline or time.")


def _validate_assignee(claim_text: str, documents: list[AssistantContextDocument]) -> None:
    match = re.search(
        r"(?:ответственный|ответственная|исполнитель|назначен|назначена)\s*[:—-]?\s+"
        r"([A-ZА-ЯЁ][a-zа-яё]+)",
        claim_text,
        re.IGNORECASE,
    )
    if match is None:
        return
    name = match.group(1).casefold()
    if not any(name in document.content.casefold() for document in documents):
        raise GroundingError("Claim contains an unsupported assignee.")


def _validate_counts(claim_text: str, documents: list[AssistantContextDocument]) -> None:
    for count, noun in re.findall(
        r"\b(\d+)\s+(письм\w*|встреч\w*|событи\w*|поручен\w*|конфликт\w*)",
        claim_text,
    ):
        expected = int(count)
        if noun.startswith("конфликт"):
            actual = len(_calendar_conflicts(documents))
        else:
            actual = len(
                {
                    document.source_id
                    for document in documents
                    if _source_matches_noun(document, noun)
                }
            )
        if expected != actual:
            raise GroundingError("Claim contains an unsupported source count.")


def _source_matches_noun(document: AssistantContextDocument, noun: str) -> bool:
    if noun.startswith("письм"):
        return document.source_type in {"email", "synthetic", "yandex_email"}
    if noun.startswith(("встреч", "событи")):
        return document.source_type == "yandex_calendar"
    if noun.startswith("поручен"):
        return (
            document.source_type == "meeting_action_item" or "поруч" in document.content.casefold()
        )
    return False


def _validate_completion_status(claim_text: str, documents: list[AssistantContextDocument]) -> None:
    checks = (
        (("перенес",), ("перенос", "перенес")),
        (("отмен",), ("отмен",)),
        (("заверш",), ("заверш",)),
        (("выполнен",), ("выполн",)),
        (("подписан",), ("подпис",)),
        (("согласовано", "утверждено"), ("согласовали", "утвердили", "согласовано", "утверждено")),
    )
    source_text = " ".join(document.content.casefold() for document in documents)
    for claim_markers, source_markers in checks:
        if any(marker in claim_text for marker in claim_markers) and not any(
            marker in source_text for marker in source_markers
        ):
            raise GroundingError("Claim contains an unsupported completion status.")


def _validate_conflicts(claim_text: str, documents: list[AssistantContextDocument]) -> None:
    if "конфликт" not in claim_text and "пересек" not in claim_text:
        return
    conflicts = _calendar_conflicts(documents)
    if (
        any(marker in claim_text for marker in ("нет", "отсутств", "не конфликт", "не пересек"))
        and conflicts
    ):
        raise GroundingError("Claim denies actual calendar conflicts.")
    if any(marker in claim_text for marker in ("есть", "обнаруж", "конфликтуют")) and not conflicts:
        raise GroundingError("Claim contains an unsupported calendar conflict.")


def _calendar_conflicts(
    documents: list[AssistantContextDocument],
) -> list[tuple[str, str]]:
    events = []
    for document in documents:
        if document.source_type != "yandex_calendar":
            continue
        start = re.search(r"Начало:\s*([^\s]+)", document.content)
        end = re.search(r"Окончание:\s*([^\s]+)", document.content)
        if start is None or end is None:
            continue
        try:
            start_at = datetime.fromisoformat(start.group(1))
            end_at = datetime.fromisoformat(end.group(1))
        except ValueError:
            continue
        events.append((document.source_id, start_at, end_at))
    conflicts = []
    for index, (left_id, left_start, left_end) in enumerate(events):
        for right_id, right_start, right_end in events[index + 1 :]:
            if left_start < right_end and right_start < left_end:
                conflicts.append((left_id, right_id))
    return conflicts

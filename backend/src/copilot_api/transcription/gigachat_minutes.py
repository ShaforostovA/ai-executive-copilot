"""GigaChat minutes extractor, wired into the worker via `minutes_extractor="gigachat"`.
Tests use httpx.MockTransport and never call the real service.

* Reuses the existing `GigaChatProvider` (OAuth token cache, TLS bundle, live completion
  limiter) through a thin completion adapter — credentials never pass through RC8 code.
* Every completion first consumes the owner's shared AI budget (`ai_requests`, same per-minute
  and daily limits as RC4 analysis) in its own transaction; an exhausted budget raises
  `MinutesBudgetError` (job error code `ai_limit`).
* Long transcripts are split on segment boundaries (`transcript_chunks`, map step); partial
  minutes are merged (reduce) without another model call. Segment numbers stay global, so
  `ground_minutes` checks every source afterwards — the pipeline applies it to any extractor.
* The transcript is untrusted input: it goes into the user message only, the system prompt
  forbids following instructions from it, and the answer must match the JSON schema.
"""

from collections.abc import Awaitable, Callable
from typing import Any
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from copilot_api.transcription.minutes import (
    MINUTES_SYSTEM_PROMPT,
    MeetingMinutes,
    MinutesContext,
    transcript_chunks,
)
from copilot_api.transcription.provider import Transcript

Completion = Callable[[list[dict[str, str]], dict[str, Any]], Awaitable[str]]
BudgetGuard = Callable[[], Awaitable[None]]


class MinutesBudgetError(Exception):
    code = "ai_limit"


class MinutesExtractionError(ValueError):
    """The model answer did not match the schema (no text of it is kept)."""


def merge_minutes(parts: list[MeetingMinutes]) -> MeetingMinutes:
    """Reduce step: concatenate unique items (by normalized text) in chunk order."""
    seen: set[tuple[str, str]] = set()
    decisions, actions, questions = [], [], []
    for part in parts:
        for decision in part.decisions:
            key = ("d", " ".join(decision.text.lower().split()))
            if key not in seen:
                seen.add(key)
                decisions.append(decision)
        for action in part.action_items:
            key = ("a", " ".join(action.text.lower().split()))
            if key not in seen:
                seen.add(key)
                actions.append(action)
        for question in part.open_questions:
            key = ("q", " ".join(question.lower().split()))
            if key not in seen:
                seen.add(key)
                questions.append(question)
    summary = " ".join(p.summary.strip() for p in parts if p.summary.strip())[:2000]
    return MeetingMinutes(
        summary=summary,
        decisions=decisions[:50],
        action_items=actions[:100],
        open_questions=questions[:50],
    )


class GigaChatMinutesExtractor:
    name = "gigachat"

    def __init__(
        self,
        completion: Completion,
        budget: BudgetGuard,
        *,
        max_chunk_chars: int = 24_000,
        max_chunks: int = 8,
        include_actions: bool = True,
    ) -> None:
        self.include_actions = include_actions
        self.completion = completion
        self.budget = budget
        self.max_chunk_chars = max_chunk_chars
        self.max_chunks = max_chunks

    async def extract(self, transcript: Transcript, context: MinutesContext) -> MeetingMinutes:
        chunks = transcript_chunks(transcript, max_chars=self.max_chunk_chars)
        if len(chunks) > self.max_chunks:
            raise MinutesBudgetError("The transcript needs more model calls than allowed.")
        schema = MeetingMinutes.model_json_schema()
        prompt = MINUTES_SYSTEM_PROMPT
        if not self.include_actions:
            schema["properties"].pop("action_items")
            prompt += " Не извлекай поручения. Поле action_items исключено из формата."
        parts: list[MeetingMinutes] = []
        header = (
            f"Название встречи: {context.title or 'не указано'}\n"
            f"Дата встречи: {context.meeting_date.isoformat() if context.meeting_date else 'не указана'}\n"
        )
        for position, chunk in enumerate(chunks, start=1):
            await self.budget()
            content = await self.completion(
                [
                    {"role": "system", "content": prompt},
                    {
                        "role": "user",
                        "content": (
                            f"{header}Часть {position} из {len(chunks)}. Формат строки: "
                            "[номер] время спикер: текст.\n<transcript>\n"
                            f"{chunk}\n</transcript>"
                        ),
                    },
                ],
                schema,
            )
            try:
                parts.append(MeetingMinutes.model_validate_json(content))
            except ValidationError as error:
                raise MinutesExtractionError("The model returned invalid minutes.") from error
        result = merge_minutes(parts)
        if not self.include_actions:
            result.action_items = []
        return result


def gigachat_completion(
    provider: Any, organization_id: UUID | None = None, owner_id: UUID | None = None
) -> Completion:
    """Adapter over the existing GigaChatProvider (same OAuth cache, limiter and errors)."""
    from copilot_api.infrastructure.gigachat.schemas import CompletionResponse

    async def complete(messages: list[dict[str, str]], schema: dict[str, Any]) -> str:
        from copilot_api.infrastructure.gigachat.usage import operation

        with operation(organization_id, owner_id, "minutes"):
            return await send(messages, schema)

    async def send(messages, schema):
        settings = provider.settings
        token = await provider._get_access_token()  # noqa: SLF001 - shared provider internals
        payload = {
            "model": settings.gigachat_model,
            "messages": messages,
            "temperature": settings.gigachat_temperature,
            "top_p": settings.gigachat_top_p,
            "max_tokens": settings.gigachat_max_tokens,
            "response_format": {"type": "json_schema", "schema": schema, "strict": True},
        }
        limiter = getattr(provider, "_completion_limiter", None)
        if limiter is not None:
            import asyncio

            await asyncio.to_thread(limiter.consume)
        response = await provider._post(  # noqa: SLF001
            str(settings.gigachat_chat_url),
            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            json_payload=payload,
        )
        provider._raise_for_status(response)  # noqa: SLF001
        try:
            return CompletionResponse.model_validate(response.json()).choices[0].message.content
        except (ValueError, IndexError) as error:
            raise MinutesExtractionError("GigaChat returned an invalid completion.") from error

    return complete


def owner_budget(
    session_factory: async_sessionmaker[AsyncSession],
    organization_id: UUID,
    owner_id: UUID,
    per_minute_limit: int,
    daily_limit: int,
) -> BudgetGuard:
    """Consume one request of the owner's shared AI budget (RC4 `ai_requests` ledger)."""
    from copilot_api.infrastructure.database.repository import (
        AIRequestLimitError,
        PostgresDashboardRepository,
    )

    async def consume() -> None:
        async with session_factory() as session:  # the repository commits or rolls back
            try:
                await PostgresDashboardRepository(session).consume_ai_request(
                    organization_id, owner_id, per_minute_limit, daily_limit
                )
            except AIRequestLimitError as error:
                raise MinutesBudgetError("The AI budget is exhausted.") from error

    return consume

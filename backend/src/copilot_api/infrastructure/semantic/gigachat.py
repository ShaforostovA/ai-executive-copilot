import asyncio
import math
import time
from collections.abc import Callable

import httpx

from copilot_api.core.config import Settings
from copilot_api.infrastructure.gigachat.errors import (
    GigaChatConfigurationError,
    GigaChatNetworkError,
    GigaChatResponseError,
    GigaChatTimeoutError,
)
from copilot_api.infrastructure.gigachat.provider import GigaChatProvider
from copilot_api.infrastructure.gigachat.usage import batch as usage_batch
from copilot_api.infrastructure.semantic.budget import (
    FileEmbeddingBudget,
    InMemoryEmbeddingBudget,
    build_embedding_budget,
)
from copilot_api.infrastructure.semantic.interfaces import EmbeddingModelInfo, EmbeddingProvider


class GigaChatEmbeddingProvider(GigaChatProvider, EmbeddingProvider):
    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient | None = None,
        budget: InMemoryEmbeddingBudget | FileEmbeddingBudget | None = None,
        clock: Callable[[], float] = time.time,
        sleeper: Callable[[float], None] | None = None,
    ) -> None:
        super().__init__(settings, client=client, clock=clock)
        self._budget = budget or build_embedding_budget(settings)
        self._embedding_semaphore = asyncio.Semaphore(settings.gigachat_embedding_max_concurrent)
        self._dimension = settings.gigachat_embedding_dimension
        self.retry_count = 0
        self.sleeper = sleeper

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            raise GigaChatConfigurationError(
                "COPILOT_GIGACHAT_EMBEDDING_DIMENSION is required until a response defines it."
            )
        return self._dimension

    @property
    def model_info(self) -> EmbeddingModelInfo:
        return EmbeddingModelInfo(
            provider="gigachat",
            model=self.settings.gigachat_embedding_model,
            revision="1",
            dimension=self.dimension,
        )

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        if any(not text.strip() for text in texts):
            raise ValueError("Embedding input must not be empty")
        vectors = []
        batch_size = self.settings.gigachat_embedding_batch_size
        for start in range(0, len(texts), batch_size):
            batch = texts[start : start + batch_size]
            with usage_batch():
                batch_vectors = await self._request_batch(batch)
                dimensions = {len(vector) for vector in batch_vectors}
                if self._dimension is not None and dimensions != {self._dimension}:
                    raise GigaChatResponseError("GigaChat embedding dimension mismatch.")
            if self._dimension is None:
                self._dimension = len(batch_vectors[0])
            vectors.extend(batch_vectors)
        return vectors

    async def _request_batch(self, texts: list[str]) -> list[list[float]]:
        async with self._embedding_semaphore:
            token = await self._get_access_token()
            refreshed = False
            for attempt in range(1, self.settings.gigachat_embedding_max_attempts + 1):
                try:
                    response = await self._post_embeddings(token, texts)
                except (GigaChatNetworkError, GigaChatTimeoutError):
                    if attempt == self.settings.gigachat_embedding_max_attempts:
                        raise
                    self.retry_count += 1
                    await self._backoff(attempt)
                    continue
                if (
                    response.status_code == 401
                    and not refreshed
                    and attempt < self.settings.gigachat_embedding_max_attempts
                ):
                    refreshed = True
                    self.retry_count += 1
                    token = await self._get_access_token(force_refresh=True)
                    continue
                if response.status_code in {429, 500, 502, 503, 504}:
                    if attempt == self.settings.gigachat_embedding_max_attempts:
                        self._raise_for_status(response)
                    self.retry_count += 1
                    await self._backoff(attempt, response)
                    continue
                self._raise_for_status(response)
                return _parse_embeddings(response, len(texts))
        raise GigaChatNetworkError("GigaChat embedding retry budget exhausted.")

    async def _post_embeddings(self, token: str, texts: list[str]) -> httpx.Response:
        await self._budget.consume()
        return await self._post(
            str(self.settings.gigachat_embeddings_url),
            headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
            json_payload={"model": self.settings.gigachat_embedding_model, "input": texts},
        )

    async def _backoff(self, attempt: int, response: httpx.Response | None = None) -> None:
        delay = min(
            self.settings.gigachat_embedding_retry_max_seconds,
            self.settings.gigachat_embedding_retry_base_seconds * (2 ** (attempt - 1)),
        )
        if response is not None:
            retry_after = response.headers.get("Retry-After")
            if retry_after and retry_after.isdigit():
                delay = min(
                    self.settings.gigachat_embedding_retry_max_seconds,
                    max(delay, float(retry_after)),
                )
        if self.sleeper is not None:
            self.sleeper(delay)
        else:
            await asyncio.sleep(delay)


def _parse_embeddings(response: httpx.Response, expected_count: int) -> list[list[float]]:
    try:
        payload = response.json()
        items = payload["data"]
        if not isinstance(items, list) or len(items) != expected_count:
            raise ValueError("Embedding count mismatch")
        ordered = sorted(items, key=lambda item: item["index"])
        if [item["index"] for item in ordered] != list(range(expected_count)):
            raise ValueError("Embedding index mismatch")
        vectors = []
        for item in ordered:
            vector = item["embedding"]
            if not vector or not all(
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
                for value in vector
            ):
                raise ValueError("Invalid embedding vector")
            vectors.append([float(value) for value in vector])
        if len({len(vector) for vector in vectors}) != 1:
            raise ValueError("Embedding dimensions differ")
        return vectors
    except (KeyError, TypeError, ValueError) as exc:
        raise GigaChatResponseError("GigaChat returned invalid embeddings.") from exc

import asyncio
import json
import os
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from copilot_api.core.config import Settings
from copilot_api.infrastructure.gigachat.errors import (
    GigaChatConfigurationError,
    GigaChatRateLimitError,
)
from copilot_api.infrastructure.gigachat.live_acceptance import _exclusive_lock


class EmbeddingBudgetExceeded(GigaChatRateLimitError):
    pass


class EmbeddingBudgetError(GigaChatConfigurationError):
    pass


class InMemoryEmbeddingBudget:
    def __init__(
        self,
        daily_limit: int,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self.daily_limit = daily_limit
        self.count = 0
        self._clock = clock or (lambda: datetime.now(UTC))
        self._date = self._clock().date()

    async def consume(self) -> None:
        today = self._clock().date()
        if today != self._date:
            self._date = today
            self.count = 0
        if self.count >= self.daily_limit:
            raise EmbeddingBudgetExceeded("Embedding request budget exceeded.")
        self.count += 1


class FileEmbeddingBudget:
    def __init__(self, counter_path: Path, daily_limit: int) -> None:
        self.counter_path = counter_path
        self.daily_limit = daily_limit

    async def consume(self) -> None:
        await asyncio.to_thread(self._consume)

    def _consume(self) -> None:
        today = datetime.now(UTC).date().isoformat()
        try:
            self.counter_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock_path = self.counter_path.with_name(f"{self.counter_path.name}.lock")
            with _exclusive_lock(lock_path):
                data = self._read(today)
                if data["date"] == today and data["count"] >= self.daily_limit:
                    raise EmbeddingBudgetExceeded("Embedding request budget exceeded.")
                next_count = 1 if data["date"] != today else data["count"] + 1
                self._write(today, next_count)
        except EmbeddingBudgetExceeded:
            raise
        except (OSError, TypeError, ValueError) as exc:
            raise EmbeddingBudgetError("Embedding budget counter is unavailable.") from exc

    def _read(self, today: str) -> dict[str, object]:
        try:
            with self.counter_path.open("r", encoding="utf-8") as counter_file:
                data = json.load(counter_file)
        except FileNotFoundError:
            return {"version": 1, "date": today, "count": 0}
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "date", "count"}
            or data["version"] != 1
            or not isinstance(data["date"], str)
            or type(data["count"]) is not int
            or data["count"] < 0
        ):
            raise ValueError("Invalid embedding budget counter")
        return data

    def _write(self, today: str, count: int) -> None:
        temporary_path = self.counter_path.with_name(
            f".{self.counter_path.name}.{os.getpid()}.{uuid4().hex}.tmp"
        )
        try:
            with temporary_path.open("x", encoding="utf-8") as counter_file:
                os.chmod(temporary_path, 0o600)
                json.dump({"version": 1, "date": today, "count": count}, counter_file)
                counter_file.flush()
                os.fsync(counter_file.fileno())
            os.replace(temporary_path, self.counter_path)
        finally:
            temporary_path.unlink(missing_ok=True)


def build_embedding_budget(settings: Settings) -> InMemoryEmbeddingBudget | FileEmbeddingBudget:
    if settings.gigachat_embedding_budget_path is not None:
        return FileEmbeddingBudget(
            settings.gigachat_embedding_budget_path,
            settings.gigachat_embedding_daily_request_limit,
        )
    return InMemoryEmbeddingBudget(settings.gigachat_embedding_daily_request_limit)

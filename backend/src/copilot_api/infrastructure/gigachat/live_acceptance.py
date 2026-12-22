import json
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from copilot_api.core.config import Settings
from copilot_api.infrastructure.gigachat.errors import (
    LiveCompletionCounterError,
    LiveCompletionLimitError,
)

_COUNTER_VERSION = 1


@contextmanager
def _exclusive_lock(path: Path) -> Iterator[None]:
    with path.open("a+b") as lock_file:
        os.chmod(path, 0o600)
        lock_file.seek(0, os.SEEK_END)
        if lock_file.tell() == 0:
            lock_file.write(b"\0")
            lock_file.flush()
        lock_file.seek(0)
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            lock_file.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)


class LiveCompletionLimiter:
    def __init__(self, counter_path: Path, limit: int) -> None:
        self.counter_path = counter_path
        self.limit = limit

    @classmethod
    def from_settings(cls, settings: Settings) -> "LiveCompletionLimiter | None":
        if settings.live_acceptance_completion_limit is None:
            return None
        return cls(
            settings.live_acceptance_completion_counter_path,
            settings.live_acceptance_completion_limit,
        )

    def problem(self) -> str | None:
        """Read-only snapshot for operators. Only consume() can reserve a call."""
        try:
            if self.counter_path.with_suffix(".pending").exists():
                return "Есть незавершённый запрос. Сверьте журнал попыток перед повтором."
            if self.limit == 0:
                return "Установлен нулевой лимит пилота."
            if self._read_count() >= self.limit:
                return "Лимит пилота исчерпан."
        except (OSError, TypeError, ValueError):
            return "Проверьте доступность и формат журнала попыток."
        return None

    def consume(self) -> None:
        try:
            self.counter_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock_path = self.counter_path.with_name(f"{self.counter_path.name}.lock")
            with _exclusive_lock(lock_path):
                count = self._read_count()
                if count >= self.limit:
                    raise LiveCompletionLimitError("Live acceptance completion limit exceeded.")
                self._write_count(count + 1)
        except LiveCompletionLimitError:
            raise
        except (OSError, TypeError, ValueError) as exc:
            raise LiveCompletionCounterError(
                "Live acceptance completion counter is unavailable."
            ) from exc

    def _read_count(self) -> int:
        try:
            with self.counter_path.open("r", encoding="utf-8") as counter_file:
                data = json.load(counter_file)
        except FileNotFoundError:
            return 0
        if (
            not isinstance(data, dict)
            or set(data) != {"version", "count"}
            or data["version"] != _COUNTER_VERSION
            or type(data["count"]) is not int
            or data["count"] < 0
        ):
            raise ValueError("Invalid live completion counter")
        return data["count"]

    def _write_count(self, count: int) -> None:
        temporary_path = self.counter_path.with_name(
            f".{self.counter_path.name}.{os.getpid()}.{uuid4().hex}.tmp"
        )
        try:
            with temporary_path.open("x", encoding="utf-8") as counter_file:
                os.chmod(temporary_path, 0o600)
                json.dump({"version": _COUNTER_VERSION, "count": count}, counter_file)
                counter_file.flush()
                os.fsync(counter_file.fileno())
            os.replace(temporary_path, self.counter_path)
        finally:
            temporary_path.unlink(missing_ok=True)

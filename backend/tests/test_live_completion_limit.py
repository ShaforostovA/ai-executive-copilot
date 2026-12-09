import json
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import pytest
from pydantic import ValidationError

from copilot_api.core.config import Settings
from copilot_api.infrastructure.gigachat.errors import (
    LiveCompletionCounterError,
    LiveCompletionLimitError,
)
from copilot_api.infrastructure.gigachat.live_acceptance import LiveCompletionLimiter


def _consume_in_process(counter_path: str) -> str:
    try:
        LiveCompletionLimiter(Path(counter_path), 3).consume()
    except LiveCompletionLimitError:
        return "blocked"
    return "consumed"


def test_counter_survives_restart_and_contains_only_counter_data(tmp_path: Path) -> None:
    counter_path = tmp_path / "counter.json"
    LiveCompletionLimiter(counter_path, 2).consume()
    LiveCompletionLimiter(counter_path, 2).consume()

    with pytest.raises(LiveCompletionLimitError):
        LiveCompletionLimiter(counter_path, 2).consume()

    assert json.loads(counter_path.read_text(encoding="utf-8")) == {"version": 1, "count": 2}
    assert set(counter_path.parent.iterdir()) == {
        counter_path,
        counter_path.with_name("counter.json.lock"),
    }


@pytest.mark.parametrize(
    "content",
    [
        "not-json",
        '{"version": 1, "count": -1}',
        '{"version": 1, "count": true}',
        '{"version": 2, "count": 0}',
    ],
)
def test_corrupt_counter_fails_closed(tmp_path: Path, content: str) -> None:
    counter_path = tmp_path / "counter.json"
    counter_path.write_text(content, encoding="utf-8")

    with pytest.raises(LiveCompletionCounterError):
        LiveCompletionLimiter(counter_path, 1).consume()

    assert counter_path.read_text(encoding="utf-8") == content


def test_unavailable_counter_fails_closed(tmp_path: Path) -> None:
    parent_file = tmp_path / "not-a-directory"
    parent_file.write_text("synthetic", encoding="utf-8")

    with pytest.raises(LiveCompletionCounterError):
        LiveCompletionLimiter(parent_file / "counter.json", 1).consume()


def test_parallel_processes_cannot_exceed_shared_limit(tmp_path: Path) -> None:
    counter_path = tmp_path / "counter.json"
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=6, mp_context=context) as executor:
        results = list(executor.map(_consume_in_process, [str(counter_path)] * 6))

    assert results.count("consumed") == 3
    assert results.count("blocked") == 3
    assert json.loads(counter_path.read_text(encoding="utf-8"))["count"] == 3


def test_production_rejects_live_acceptance_limit() -> None:
    with pytest.raises(ValidationError, match="development/test only"):
        Settings(
            _env_file=None,
            environment="production",
            live_acceptance_completion_limit=3,
        )

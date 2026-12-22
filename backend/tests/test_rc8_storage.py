"""RC8.2 audio storage and worker runtime without a database (synthetic data only)."""

import asyncio
import os
import time
from pathlib import Path
from uuid import uuid4

import pytest
from rc8_audio_fixtures import directory_link, write_wav

from copilot_api.transcription.audio import AudioValidationError, UploadLimits
from copilot_api.transcription.runtime import SubprocessPipeline, WorkerCrashedError
from copilot_api.transcription.settings import TranscriptionSettings
from copilot_api.transcription.storage import (
    AudioStorage,
    UploadIncompleteError,
    UploadTooLargeError,
)
from copilot_api.transcription.timezones import to_zone, zone_label


def run(coro):  # noqa: ANN001, ANN201
    return asyncio.run(coro)


async def chunked(data: bytes, sizes: list[int]):  # noqa: ANN201
    position = 0
    for size in sizes:
        yield data[position : position + size]
        position += size
    if position < len(data):
        yield data[position:]


@pytest.fixture
def storage(tmp_path: Path) -> AudioStorage:
    return AudioStorage(tmp_path / "store", min_free_percent=0)


def wav_bytes(tmp_path: Path) -> bytes:
    return write_wav(tmp_path / "a.wav", 1.0).read_bytes()


@pytest.mark.parametrize("sizes", [[1] * 100, [3, 7, 61, 500], [10**7]])
def test_receive_counts_bytes_whatever_the_chunking(storage, tmp_path, sizes) -> None:  # noqa: ANN001
    data = wav_bytes(tmp_path)
    token = uuid4()
    received = run(
        storage.receive(
            chunked(data, sizes),
            token,
            file_name="a.wav",
            expected_bytes=len(data),
            limits=UploadLimits(),
        )
    )
    assert received.size_bytes == len(data) and received.part_path.read_bytes() == data
    if os.name == "posix":
        assert oct(received.part_path.stat().st_mode & 0o777) == "0o600"
    final = storage.commit(received.part_path, uuid4(), uuid4())
    assert final.read_bytes() == data and not received.part_path.exists()


def test_more_bytes_than_declared_stop_the_upload(storage, tmp_path) -> None:  # noqa: ANN001
    data = wav_bytes(tmp_path)
    token = uuid4()
    with pytest.raises(UploadTooLargeError):
        run(
            storage.receive(
                chunked(data + b"\0" * 5000, [4096] * 10),
                token,
                file_name="a.wav",
                expected_bytes=len(data),
                limits=UploadLimits(),
            )
        )
    assert not storage.part_path(token).exists()
    # the configured limit wins over the declaration
    with pytest.raises((UploadTooLargeError, AudioValidationError)):
        run(
            storage.receive(
                chunked(data, [100]),
                uuid4(),
                file_name="a.wav",
                expected_bytes=len(data),
                limits=UploadLimits(max_bytes=1000),
            )
        )


def test_truncated_and_non_audio_uploads_leave_nothing(storage, tmp_path) -> None:  # noqa: ANN001
    data = wav_bytes(tmp_path)
    with pytest.raises(UploadIncompleteError):
        run(
            storage.receive(
                chunked(data[:-1], [500]),
                uuid4(),
                file_name="a.wav",
                expected_bytes=len(data),
                limits=UploadLimits(),
            )
        )
    fake = b"MZ" + b"\0" * 200  # an executable header, not audio
    with pytest.raises(AudioValidationError):
        run(
            storage.receive(
                chunked(fake, [1] * 70),
                uuid4(),
                file_name="a.wav",
                expected_bytes=len(fake),
                limits=UploadLimits(),
            )
        )
    assert list((storage.root / "incoming").iterdir()) == []


def test_paths_cannot_escape_and_sweep_spares_fresh_and_known_files(storage) -> None:  # noqa: ANN001
    storage.ensure_layout()
    with pytest.raises(ValueError):
        storage._inside(storage.root / ".." / "etc")  # noqa: SLF001
    org = uuid4()
    known, orphan, fresh = uuid4(), uuid4(), uuid4()
    for key in (known, orphan, fresh):
        path = storage.audio_path(org, key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
    old = time.time() - 10_000
    for key in (known, orphan):
        os.utime(storage.audio_path(org, key), (old, old))
    assert storage.sweep({known}, 3600) == 1
    assert storage.audio_path(org, known).exists() and storage.audio_path(org, fresh).exists()
    assert not storage.audio_path(org, orphan).exists()
    assert storage.delete(org, orphan)  # already gone counts as deleted


@pytest.mark.parametrize("linked", ["incoming", "audio", "organization"])
def test_sweep_never_follows_directory_links(storage, tmp_path, linked):
    outside = tmp_path / "outside"
    outside.mkdir()
    storage.root.mkdir()
    link = storage.root / linked
    folder = outside
    if linked == "organization":
        link = storage.root / "audio" / str(uuid4())
        link.parent.mkdir()
    if linked == "audio":
        folder = outside / str(uuid4())
        folder.mkdir()
    directory_link(link, outside)
    original = folder / ("file.part" if linked == "incoming" else str(uuid4()))
    original.write_bytes(b"untouched")
    past = time.time() - 10_000
    os.utime(original, (past, past))
    assert storage.sweep(set(), 3600) == 0
    assert original.read_bytes() == b"untouched"


def test_zone_labels_never_guess() -> None:
    from datetime import UTC, datetime, timedelta, timezone

    assert zone_label(datetime(2026, 12, 14, tzinfo=UTC), None) == "+00:00"
    tz5 = timezone(timedelta(hours=5))
    assert zone_label(datetime(2026, 12, 14, tzinfo=tz5), None) == "+05:00"
    assert zone_label(None, "Asia/Yekaterinburg") == "Asia/Yekaterinburg"
    assert zone_label(None, "Mars/Olympus") is None
    assert zone_label(None, None) is None
    assert to_zone("+05:30") is not None and to_zone("+25:00") is None


def test_child_crash_is_reported_as_retryable(tmp_path, monkeypatch) -> None:  # noqa: ANN001
    settings = TranscriptionSettings(
        _env_file=None, provider="mock", storage_dir=tmp_path, work_dir=tmp_path / "w"
    )
    pipeline = SubprocessPipeline(settings, tmp_path / "w")
    from copilot_api.transcription import runtime

    monkeypatch.setattr(runtime, "_child_main", _crash)
    from copilot_api.transcription.pipeline import JobSpec

    with pytest.raises(WorkerCrashedError) as error:
        run(pipeline.run(JobSpec("crash", tmp_path / "missing.wav")))
    assert error.value.code == "worker_crashed"
    assert list((tmp_path / "w").iterdir()) == []


def _crash(*args: object) -> None:  # child process: dies like an OOM kill, no message
    os._exit(137)


def test_worker_process_resolves_foreign_keys_without_the_web_app() -> None:
    """Regression (found by the live vertical slice): the worker imports only RC8 modules;
    foreign keys to organizations/users must still resolve (NoReferencedTableError)."""
    import subprocess
    import sys

    code = (
        "import copilot_api.transcription.queue\n"
        "from copilot_api.transcription.models import MeetingRecording\n"
        "print(sorted(fk.column.table.name for fk in MeetingRecording.__table__.foreign_keys))\n"
    )
    output = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True, timeout=60
    ).stdout
    assert "organizations" in output and "users" in output

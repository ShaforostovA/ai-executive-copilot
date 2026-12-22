"""Regression tests for the RC8.1 self-review (docs/RC8_REVIEW.md, findings F1–F14).

Synthetic audio and fake engines only; tests that need ffmpeg are skipped (and reported as
skipped) when it is not installed.
"""

import asyncio
import logging
import os
import shutil
import sys
import time
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from rc8_audio_fixtures import directory_link, write_wav

from copilot_api.transcription.audio import AudioFormat, UploadLimits
from copilot_api.transcription.chunking import merge_chunks, plan_chunks, trim_repeated_prefix
from copilot_api.transcription.hardware import HardwareProfile
from copilot_api.transcription.media import MediaInfo, MediaTools
from copilot_api.transcription.minutes import (
    ActionItem,
    Decision,
    MeetingMinutes,
    MinutesContext,
    _name_mentioned,
    _resolve_due,
    ground_minutes_with_report,
    text_support,
)
from copilot_api.transcription.mock import MockTranscriptionProvider
from copilot_api.transcription.pipeline import (
    JobSpec,
    PipelineConfig,
    TranscriptionPipeline,
    sweep_stale_work_dirs,
)
from copilot_api.transcription.provider import (
    CancellationToken,
    InsufficientStorageError,
    Transcript,
    TranscriptionCancelledError,
    TranscriptionRejectedError,
    TranscriptionRequest,
    TranscriptionTooLongError,
    TranscriptionUnavailableError,
    TranscriptSegment,
)
from copilot_api.transcription.whisper import FasterWhisperProvider, WhisperConfig
from copilot_api.transcription.worker import (
    InMemoryJobSource,
    JobOutcome,
    TranscriptionWorker,
    WorkerConfig,
)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not installed")
posix_only = pytest.mark.skipif(os.name != "posix", reason="process groups are POSIX")


def run(coro):
    return asyncio.run(coro)


def transcript_of(*texts: str) -> Transcript:
    segments = tuple(
        TranscriptSegment(i * 5_000, i * 5_000 + 4_000, text) for i, text in enumerate(texts)
    )
    return Transcript("ru", len(texts) * 5_000, segments, "m", "m")


# --- F1/F2: bounded output capture and process-group kill ---------------------------------------


def test_f1_huge_stderr_is_drained_not_buffered() -> None:
    noisy = [
        sys.executable,
        "-c",
        "import sys\nfor _ in range(4000): sys.stderr.write('x' * 10000 + '\\n')\nsys.exit(3)",
    ]
    started = time.monotonic()
    with pytest.raises(TranscriptionRejectedError, match="could not be decoded") as error:
        run(MediaTools()._run(noisy, None, timeout=60))
    assert "xxxx" not in str(error.value)  # stderr never reaches messages
    assert time.monotonic() - started < 30


def test_f1_oversized_stdout_is_rejected() -> None:
    chatty = [sys.executable, "-c", "import sys; sys.stdout.write('{' * 3_000_000)"]
    with pytest.raises(TranscriptionRejectedError, match="too large"):
        run(MediaTools()._run(chatty, None, timeout=60))


@posix_only
def test_f2_cancel_kills_the_whole_process_group(tmp_path) -> None:
    pid_file = tmp_path / "child.pid"
    script = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(60)\n"
    )

    async def cancel_when_child_started():
        cancel = CancellationToken()

        async def watch():
            while not pid_file.exists() or not pid_file.read_text():
                await asyncio.sleep(0.05)
            cancel.cancel("cancelled")

        watcher = asyncio.create_task(watch())
        try:
            await MediaTools()._run([sys.executable, "-c", script], cancel, timeout=30)
        finally:
            watcher.cancel()

    with pytest.raises(TranscriptionCancelledError):
        run(cancel_when_child_started())
    child = int(pid_file.read_text())
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(child, 0)
        except ProcessLookupError:
            break
        # The orphan is re-parented to init and reaped there; until then it may be a zombie.
        status = Path(f"/proc/{child}/stat")
        if status.exists() and status.read_text().split(") ", 1)[1].startswith("Z"):
            break
        time.sleep(0.05)
    else:
        pytest.fail("the grandchild process survived cancellation")


# --- F3: duration and size caps against lying container headers ---------------------------------


@needs_ffmpeg
def test_f3_normalize_caps_decoded_duration(tmp_path) -> None:
    source = write_wav(tmp_path / "long.wav", 6.0, rate=8_000)
    tools = MediaTools()
    capped = run(tools.normalize(source, tmp_path / "n.flac", max_seconds=2))
    assert 2_900 <= run(tools.probe(capped)).duration_ms <= 3_100  # limit + 1 s


class LyingProbe(MediaTools):
    """The upload's header claims one second; the normalized file tells the truth."""

    async def probe(self, source, cancel=None):
        info = await super().probe(source, cancel)
        if source.suffix == ".wav":
            return MediaInfo(1.0, info.audio_codec, info.sample_rate, info.channels, False)
        return info


@needs_ffmpeg
def test_f3_duration_is_rechecked_after_normalization(tmp_path) -> None:
    source = write_wav(tmp_path / "claims-short.wav", 8.0, rate=8_000)
    pipeline = TranscriptionPipeline(
        MockTranscriptionProvider(),
        LyingProbe(),
        work_root=tmp_path / "work",
        config=PipelineConfig(limits=UploadLimits(max_duration_seconds=5)),
    )
    with pytest.raises(TranscriptionTooLongError):
        run(pipeline.run(JobSpec("j", source)))
    assert list((tmp_path / "work").iterdir()) == []


# --- F4: disk guard and sweeping work directories of killed workers -----------------------------


@needs_ffmpeg
def test_f4_insufficient_disk_is_a_retryable_error(tmp_path) -> None:
    source = write_wav(tmp_path / "a.wav", 2.0)
    pipeline = TranscriptionPipeline(
        MockTranscriptionProvider(),
        MediaTools(),
        work_root=tmp_path / "work",
        config=PipelineConfig(min_free_disk_mb=1024 * 1024 * 1024),  # 1 PB reserve
    )
    with pytest.raises(InsufficientStorageError) as error:
        run(pipeline.run(JobSpec("j", source)))
    assert error.value.code == "insufficient_storage"
    assert isinstance(error.value, TranscriptionUnavailableError)
    assert list((tmp_path / "work").iterdir()) == []

    jobs = InMemoryJobSource()
    jobs.submit(JobSpec("disk", source))
    assert run(TranscriptionWorker(jobs, pipeline).run_once()) is JobOutcome.RETRY
    assert jobs.failures["disk"] == (JobOutcome.RETRY, "insufficient_storage")


def test_f4_required_disk_budget() -> None:
    config = PipelineConfig(chunk_ms=600_000, overlap_ms=2_000, min_free_disk_mb=256)
    hour = config.required_disk_bytes(3_600_000)
    assert 115_200_000 < hour < 115_200_000 + 20_000_000 + 300 * 1024 * 1024


def test_f4_sweep_removes_only_old_job_directories(tmp_path) -> None:
    old, fresh, other = tmp_path / "job-old", tmp_path / "job-new", tmp_path / "keep-me"
    for directory in (old, fresh, other):
        directory.mkdir()
        (directory / "normalized.flac").write_bytes(b"x")
    target = tmp_path / "outside"
    target.mkdir()
    directory_link(tmp_path / "job-link", target)
    past = time.time() - 10_000
    for path in (old, other):
        os.utime(path, (past, past))
    link = tmp_path / "job-link"
    if os.utime in os.supports_follow_symlinks:
        os.utime(link, (past, past), follow_symlinks=False)
    assert sweep_stale_work_dirs(tmp_path, older_than_seconds=3_600) == 1
    assert not old.exists() and fresh.exists() and other.exists() and target.exists()
    assert link.is_symlink() or link.is_junction()
    assert sweep_stale_work_dirs(tmp_path / "missing", 1) == 0


# --- F5: chunk boundaries -----------------------------------------------------------------------


def test_f5_engine_times_past_the_cut_are_clamped() -> None:
    plans = plan_chunks(130_000, 60_000, 2_000)
    # An engine may claim times far beyond the 62 s it was given.
    first = Transcript("ru", 900_000, (TranscriptSegment(1_000, 500_000, "а б в"),), "m", "m")
    empty = [Transcript("ru", p.duration_ms, (), "m", "m") for p in plans[1:]]
    merged = merge_chunks(plans, [first, *empty], duration_ms=130_000, language="ru")
    # Unclamped, [1 s, 130 s] had its midpoint in chunk 1 and the words were silently lost.
    assert [(s.start_ms, s.end_ms) for s in merged.segments] == [(1_000, 62_000)]
    late = Transcript("ru", 900_000, (TranscriptSegment(50_000, 900_000, "хвост"),), "m", "m")
    merged = merge_chunks(plans, [late, *empty], duration_ms=130_000, language="ru")
    assert [(s.start_ms, s.end_ms) for s in merged.segments] == [(50_000, 62_000)]


def test_f5_repeated_words_at_a_cut_are_trimmed() -> None:
    plans = plan_chunks(120_000, 60_000, 2_000)
    first = Transcript(
        "ru", 62_000, (TranscriptSegment(55_000, 61_000, "Подготовьте отчёт к пятнице."),), "m", "m"
    )
    # The next chunk starts at 58 s and hears the tail of the same phrase again.
    second = Transcript(
        "ru",
        62_000,
        (
            TranscriptSegment(1_000, 5_000, "отчёт к пятнице, и ещё смету"),
            TranscriptSegment(6_000, 9_000, "Следующий вопрос."),
        ),
        "m",
        "m",
    )
    merged = merge_chunks(plans, [first, second], duration_ms=120_000, language="ru")
    assert [s.text for s in merged.segments] == [
        "Подготовьте отчёт к пятнице.",
        "и ещё смету",
        "Следующий вопрос.",
    ]


def test_f5_trim_repeated_prefix_rules() -> None:
    assert trim_repeated_prefix("мы утвердили бюджет", "Утвердили бюджет. Дальше") == "Дальше"
    assert trim_repeated_prefix("мы утвердили бюджет", "бюджет большой") == "бюджет большой"
    assert trim_repeated_prefix("а б", "А, б") == ""
    assert trim_repeated_prefix("", "текст") == "текст"


# --- F6–F9: minutes grounding -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "said", "expected"),
    [
        ("Анна", "Нужно аннулировать договор.", False),
        ("Анна", "Анне подготовить договор.", True),
        ("Иван", "Ивашко проверит цены.", False),
        ("Иван", "Иваном уже сделано, Иван проверит.", True),
        ("Мария", "Марию попросим.", True),
        ("Игорь", "Игорю отправить.", True),
        ("Мария Петрова", "Мария, подготовь медиаплан.", False),
        ("Мария Петрова", "Мария Петровна, нет — Петровой поручим.", True),
        ("Ольга", "С Ольгой согласуем.", True),
        ("Ольга", "Ольгина идея.", False),  # a possessive is not an address; stay conservative
        ("Ян", "Януш согласует.", False),
    ],
)
def test_f6_assignee_name_matching(name, said, expected) -> None:
    assert _name_mentioned(name, [said]) is expected


@pytest.mark.parametrize(
    ("text", "due"),
    [
        ("Нужно довести показатель до среднего уровня.", None),
        ("Нужно снизить расходы до 2.5 процента.", None),
        ("Нужно снизить до 3,5.", None),
        ("Нужно снизить до 2.50%.", None),
        ("Нужно сдать до 15.12.", date(2026, 12, 15)),
        ("Нужно сдать до 12.12.", None),  # before the meeting (14.12): ambiguous, no date
        ("Нужно сдать к 05.01.", date(2027, 1, 5)),
        ("Нужно сдать до 15.12.2027.", date(2027, 12, 15)),
        ("Нужно сдать до среды.", date(2026, 12, 16)),
        ("Нужно сдать к пятнице.", date(2026, 12, 18)),
        ("Нужно сдать до понедельника.", date(2026, 12, 21)),
    ],
)
def test_f7_due_date_patterns(text, due) -> None:
    resolved, _wording = _resolve_due(text, MinutesContext(meeting_date=date(2026, 12, 14)))
    assert resolved == due


def test_f8_model_dates_are_recomputed_from_the_wording() -> None:
    transcript = transcript_of(
        "Ольга, проверь договор до пятницы.", "Сделать смету к концу месяца."
    )
    model = MeetingMinutes(
        summary="s",
        action_items=[
            ActionItem(
                text="проверить договор",
                assignee="Ольга",
                due_date=date(2026, 12, 25),  # wrong Friday
                due_text="до пятницы",
                source_segments=[0],
            ),
            ActionItem(
                text="сделать смету",
                due_date=date(2026, 12, 31),  # the model resolved a vague phrase on its own
                due_text="к концу месяца",
                source_segments=[1],
            ),
        ],
    )
    grounded, report = ground_minutes_with_report(
        model, transcript, MinutesContext(meeting_date=date(2026, 12, 14))
    )
    first, second = grounded.action_items
    assert (first.due_date, first.due_text) == (date(2026, 12, 18), "до пятницы")
    assert (second.due_date, second.due_text) == (None, "к концу месяца")
    assert (report.due_dates_corrected, report.due_dates_removed) == (1, 1)
    assert report.warnings() == ["minutes_due_date_adjusted"]


def test_f9_items_not_supported_by_their_sources_are_dropped() -> None:
    transcript = transcript_of(
        "Давайте бюджет на первый квартал утвердим.", "Мария, подготовь медиаплан."
    )
    model = MeetingMinutes(
        summary="s",
        decisions=[
            Decision(text="Утвердить бюджет первого квартала", source_segments=[0]),
            Decision(text="Уволить подрядчика и закрыть филиал", source_segments=[0]),
        ],
        action_items=[
            ActionItem(text="Подготовить медиаплан", assignee="Мария", source_segments=[1]),
            ActionItem(text="Перевести деньги поставщику", assignee="Мария", source_segments=[1]),
        ],
    )
    grounded, report = ground_minutes_with_report(model, transcript)
    assert [d.text for d in grounded.decisions] == ["Утвердить бюджет первого квартала"]
    assert [a.text for a in grounded.action_items] == ["Подготовить медиаплан"]
    assert (report.decisions_dropped, report.actions_dropped) == (1, 1)
    assert "minutes_items_unsupported" in report.warnings()
    assert text_support("Да.", ["что угодно"]) == 1.0


@needs_ffmpeg
def test_f9_pipeline_reports_grounding_warnings_without_text(tmp_path, caplog) -> None:
    source = write_wav(tmp_path / "m.wav", 10.0, rate=8_000)

    class InventingExtractor:
        name = "inventing"

        async def extract(self, transcript, context):
            return MeetingMinutes(
                summary="s",
                decisions=[Decision(text="Секретное выдуманное решение", source_segments=[0])],
            )

    pipeline = TranscriptionPipeline(
        MockTranscriptionProvider(),
        MediaTools(),
        work_root=tmp_path / "work",
        extractor=InventingExtractor(),
    )
    with caplog.at_level(logging.DEBUG):
        result = run(pipeline.run(JobSpec("j", source)))
    assert result.minutes is not None and result.minutes.decisions == []
    assert "minutes_items_unsupported" in result.warnings
    assert "Секретное" not in caplog.text


# --- F10/F11: whisper error classes and hallucination filter ------------------------------------

BIG_HOST = HardwareProfile(8, 16_000, 12_000, 0, "not_installed")


class ScriptedModel:
    lines: list = []
    fail_at: int | None = None
    error: Exception = RuntimeError("x")

    def __init__(self, model, **kwargs) -> None:
        pass

    def transcribe(self, path, **kwargs):
        def generate():
            for index, line in enumerate(type(self).lines):
                if index == type(self).fail_at:
                    raise type(self).error
                yield line

        return generate(), SimpleNamespace(duration=60.0, language="ru")


def scripted_provider(tmp_path, lines, fail_at=None, error=None) -> FasterWhisperProvider:
    model = type("Model", (ScriptedModel,), {"lines": lines, "fail_at": fail_at, "error": error})
    loader = lambda name: SimpleNamespace(WhisperModel=model)  # noqa: E731
    return FasterWhisperProvider(
        WhisperConfig(model="small", model_dir=tmp_path), hardware=BIG_HOST, module_loader=loader
    )


def line(start, end, text, no_speech=0.01, logprob=-0.2):
    return SimpleNamespace(
        start=start, end=end, text=text, no_speech_prob=no_speech, avg_logprob=logprob
    )


def transcribe(provider, tmp_path):
    audio = write_wav(tmp_path / "a.wav", 1.0)
    request = TranscriptionRequest(audio, AudioFormat.WAV, "ru", duration_ms=60_000)
    return run(provider.transcribe(request))


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (RuntimeError("CUDA failed with error out of memory"), TranscriptionUnavailableError),
        (MemoryError(), TranscriptionUnavailableError),
        (ValueError("Invalid data found when processing input"), TranscriptionRejectedError),
    ],
)
def test_f10_errors_during_lazy_decoding_are_classified(tmp_path, error, expected) -> None:
    provider = scripted_provider(tmp_path, [line(0, 1, "раз"), line(1, 2, "два")], 1, error)
    with pytest.raises(expected) as raised:
        transcribe(provider, tmp_path)
    assert type(error).__name__ in str(raised.value)
    assert "Invalid data" not in str(raised.value) and "CUDA failed" not in str(raised.value)


def test_f11_known_hallucinations_are_filtered(tmp_path) -> None:
    lines = [
        line(0, 4, "Коллеги, начинаем."),
        line(4, 8, "Субтитры сделал DimaTorzok"),
        line(8, 12, "Продолжение следует..."),
        line(12, 30, "Спасибо.", no_speech=0.9, logprob=-1.5),  # silence decoded as text
        line(30, 33, "Бюджет утверждён."),
        line(33, 36, "Бюджет утверждён."),
        line(36, 39, "Бюджет утверждён!"),  # third identical in a row: a decoding loop
        line(39, 42, "Следующий вопрос."),
    ]
    transcript = transcribe(scripted_provider(tmp_path, lines), tmp_path)
    assert [s.text for s in transcript.segments] == [
        "Коллеги, начинаем.",
        "Бюджет утверждён.",
        "Бюджет утверждён.",
        "Следующий вопрос.",
    ]
    assert transcript.warnings == ("asr_hallucinations_filtered",)


def test_f11_clean_speech_has_no_warning(tmp_path) -> None:
    transcript = transcribe(scripted_provider(tmp_path, [line(0, 2, "Добрый день.")]), tmp_path)
    assert transcript.warnings == () and len(transcript.segments) == 1


# --- F12: the worker survives a failing job source and never logs content ------------------------


class FlakySource(InMemoryJobSource):
    def __init__(self, fail_claim=False, fail_complete=False, fail_fail=False) -> None:
        super().__init__()
        self.fail_claim, self.fail_complete, self.fail_fail = fail_claim, fail_complete, fail_fail

    async def claim(self):
        if self.fail_claim:
            raise ConnectionError("db at 10.0.0.5 refused password=secret")
        return await super().claim()

    async def complete(self, job_id, result):
        if self.fail_complete:
            raise ConnectionError("db down while saving 'Секретная фраза'")
        await super().complete(job_id, result)

    async def fail(self, job_id, outcome, error_code):
        if self.fail_fail:
            raise ConnectionError("db down")
        await super().fail(job_id, outcome, error_code)


@needs_ffmpeg
def test_f12_storage_errors_hand_the_job_back(tmp_path, caplog) -> None:
    source = write_wav(tmp_path / "a.wav", 2.0)
    pipeline = TranscriptionPipeline(
        MockTranscriptionProvider(), MediaTools(), work_root=tmp_path / "work"
    )
    jobs = FlakySource(fail_complete=True)
    jobs.submit(JobSpec("j", source))
    with caplog.at_level(logging.INFO):
        assert run(TranscriptionWorker(jobs, pipeline).run_once()) is JobOutcome.RETRY
    assert jobs.failures["j"] == (JobOutcome.RETRY, "result_store_failed")

    broken = FlakySource(fail_complete=True, fail_fail=True)
    broken.submit(JobSpec("k", source))
    with caplog.at_level(logging.INFO):
        assert run(TranscriptionWorker(broken, pipeline).run_once()) is JobOutcome.RETRY
    assert "Секретная" not in caplog.text and "ConnectionError" in caplog.text


def test_f12_claim_errors_do_not_stop_the_worker(tmp_path, caplog) -> None:
    jobs = FlakySource(fail_claim=True)
    worker = TranscriptionWorker(
        jobs,
        TranscriptionPipeline(MockTranscriptionProvider(), MediaTools(), work_root=tmp_path),
        WorkerConfig(idle_sleep_seconds=0.02),
    )

    async def run_briefly():
        stop = asyncio.Event()
        asyncio.get_running_loop().call_later(0.2, stop.set)
        await worker.run_forever(stop)

    with caplog.at_level(logging.INFO):
        run(run_briefly())
    assert "password" not in caplog.text and "10.0.0.5" not in caplog.text
    assert "ConnectionError" in caplog.text


def test_f12_worker_sweeps_stale_directories_on_start(tmp_path) -> None:
    stale = tmp_path / "job-dead"
    stale.mkdir()
    past = time.time() - 100_000
    os.utime(stale, (past, past))
    worker = TranscriptionWorker(
        InMemoryJobSource(),
        TranscriptionPipeline(MockTranscriptionProvider(), MediaTools(), work_root=tmp_path),
        WorkerConfig(idle_sleep_seconds=0.01, sweep_work_dir=tmp_path, job_timeout_seconds=60),
    )
    stop = asyncio.Event()
    stop.set()
    run(worker.run_forever(stop))
    assert not stale.exists()

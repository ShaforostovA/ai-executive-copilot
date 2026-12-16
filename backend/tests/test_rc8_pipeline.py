"""RC8 core: media tools (real ffmpeg on synthetic audio), chunking, diarization, hardware,
minutes extraction and grounding, pipeline, worker and cancellation."""

import asyncio
import shutil
import sys
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

import pytest
from rc8_audio_fixtures import write_wav

from copilot_api.transcription.audio import UploadLimits
from copilot_api.transcription.chunking import merge_chunks, plan_chunks
from copilot_api.transcription.diarization import MockDiarizer, SpeakerTurn, assign_speakers
from copilot_api.transcription.gigachat_minutes import MinutesBudgetError
from copilot_api.transcription.hardware import detect_hardware, plan_local_engine
from copilot_api.transcription.media import MediaTimeoutError, MediaTools, parse_probe
from copilot_api.transcription.minutes import (
    ActionItem,
    Decision,
    MeetingMinutes,
    MinutesContext,
    MockMinutesExtractor,
    ground_minutes,
)
from copilot_api.transcription.mock import MockTranscriptionProvider
from copilot_api.transcription.pipeline import JobSpec, PipelineConfig, TranscriptionPipeline
from copilot_api.transcription.provider import (
    CancellationToken,
    NoAudioError,
    Transcript,
    TranscriptionCancelledError,
    TranscriptionRejectedError,
    TranscriptionTooLongError,
    TranscriptionUnavailableError,
    TranscriptSegment,
)
from copilot_api.transcription.schemas import ProcessingStage
from copilot_api.transcription.worker import (
    InMemoryJobSource,
    JobOutcome,
    TranscriptionWorker,
    WorkerConfig,
)

HAS_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAS_FFMPEG, reason="ffmpeg/ffprobe not installed")


def run(coro):
    return asyncio.run(coro)


def seg(start: int, end: int, text: str = "текст", speaker: str | None = None):
    return TranscriptSegment(start, end, text, speaker)


# --- chunking ------------------------------------------------------------------------------------


def test_plan_chunks_covers_recording_with_overlap() -> None:
    plans = plan_chunks(25 * 60_000, 10 * 60_000, 2_000)
    assert [(p.own_from_ms, p.own_until_ms) for p in plans] == [
        (0, 600_000),
        (600_000, 1_200_000),
        (1_200_000, 1_500_000),
    ]
    assert plans[0].start_ms == 0 and plans[0].end_ms == 602_000
    assert plans[1].start_ms == 598_000 and plans[2].end_ms == 1_500_000
    assert plan_chunks(30_000, 600_000, 2_000)[0].duration_ms == 30_000
    tail = plan_chunks(601_000, 600_000, 2_000)  # 1 s remainder is folded into the last chunk
    assert len(tail) == 1 and tail[0].own_until_ms == 601_000
    with pytest.raises(ValueError):
        plan_chunks(10_000, 3_000, 2_000)


def test_merge_drops_overlap_duplicates_and_offsets_timestamps() -> None:
    plans = plan_chunks(20_000, 10_000, 1_000)
    first = Transcript(
        "ru",
        11_000,
        (seg(0, 4_000, "раз", "A"), seg(9_000, 10_800, "граница", "A")),
        "m",
        "m",
        diarized=True,
    )
    # Second chunk starts at 9 s: the same phrase at 0–1.8 s is the overlap duplicate.
    second = Transcript(
        "ru",
        11_000,
        (seg(0, 1_800, "граница", "B"), seg(3_000, 6_000, "два", "B")),
        "m",
        "m",
        diarized=True,
    )
    merged = merge_chunks(plans, [first, second], duration_ms=20_000, language="ru")
    assert [(s.start_ms, s.end_ms, s.text) for s in merged.segments] == [
        (0, 4_000, "раз"),
        (9_000, 10_800, "граница"),
        (12_000, 15_000, "два"),
    ]
    assert all(s.speaker is None for s in merged.segments)  # per-chunk labels are not reliable
    assert "chunk_speakers_dropped" in merged.warnings and not merged.diarized
    single = merge_chunks(plans[:1], [first], duration_ms=10_000, language="ru")
    assert single.segments[0].speaker == "A"
    with pytest.raises(ValueError):
        merge_chunks(plans, [first], duration_ms=20_000, language="ru")


# --- diarization ---------------------------------------------------------------------------------


def test_assign_speakers_anonymizes_and_never_guesses() -> None:
    transcript = Transcript(
        "ru",
        30_000,
        (seg(0, 4_000), seg(5_000, 9_000), seg(10_000, 14_000), seg(20_000, 22_000)),
        "m",
        "m",
    )
    turns = [
        SpeakerTurn(0, 4_500, "spk_7"),
        SpeakerTurn(4_500, 9_500, "spk_2"),
        SpeakerTurn(9_500, 15_000, "spk_7"),
        SpeakerTurn(21_700, 22_500, "spk_2"),  # covers only 15 % of the last segment
    ]
    result = assign_speakers(transcript, turns)
    assert [s.speaker for s in result.segments] == ["S1", "S2", "S1", None]
    assert result.diarized and result.speakers == ["S1", "S2"]
    empty = assign_speakers(transcript, [])
    assert not empty.diarized and all(s.speaker is None for s in empty.segments)


def test_mock_diarizer() -> None:
    turns = run(MockDiarizer(window_ms=10_000, speakers=3).diarize(Path("x"), duration_ms=35_000))
    assert [t.speaker for t in turns] == ["spk_0", "spk_1", "spk_2", "spk_0"]
    assert turns[-1].end_ms == 35_000
    with pytest.raises(TranscriptionUnavailableError):
        run(MockDiarizer(fail=True).diarize(Path("x"), duration_ms=1_000))
    with pytest.raises(ValueError):
        SpeakerTurn(5, 5, "x")


# --- hardware ------------------------------------------------------------------------------------


def fake_files(files: dict[str, str]):
    return lambda path: files.get(path)


MEMINFO_VPS = "MemTotal:        3984588 kB\nMemFree: 1 kB\nMemAvailable:    2048000 kB\n"


def test_detect_hardware_respects_cgroup_limits() -> None:
    profile = detect_hardware(
        read=fake_files(
            {
                "/proc/meminfo": "MemTotal: 16384000 kB\nMemAvailable: 12000000 kB\n",
                "/sys/fs/cgroup/cpu.max": "150000 100000",
                "/sys/fs/cgroup/memory.max": str(2 * 1024**3),
            }
        ),
        cpu_affinity=lambda: 8,
        cuda_probe=lambda: (0, "not_installed"),
    )
    assert profile.cpu_count == 2 and profile.memory_total_mb == 2048
    assert profile.memory_available_mb == 2048
    unlimited = detect_hardware(
        read=fake_files({"/proc/meminfo": MEMINFO_VPS, "/sys/fs/cgroup/cpu.max": "max 100000"}),
        cpu_affinity=lambda: 2,
        cuda_probe=lambda: (1, "ctranslate2"),
    )
    assert unlimited.cpu_count == 2 and unlimited.memory_total_mb == 3891
    assert unlimited.cuda_devices == 1


def test_engine_plan_refuses_heavy_models_on_vps() -> None:
    vps = detect_hardware(
        read=fake_files({"/proc/meminfo": MEMINFO_VPS}),
        cpu_affinity=lambda: 2,
        cuda_probe=lambda: (0, "not_installed"),
    )
    assert not plan_local_engine(vps, "small").allowed  # 1600 + 1024 reserve > 2000 available
    assert plan_local_engine(vps, "tiny").allowed
    assert not plan_local_engine(vps, "large-v3").allowed
    assert not plan_local_engine(vps, "nope").allowed
    assert not plan_local_engine(vps, "tiny", device="cuda").allowed
    big = replace(vps, cpu_count=8, memory_available_mb=12_000)
    plan = plan_local_engine(big, "large-v3-turbo")
    assert plan.allowed and plan.device == "cpu" and plan.cpu_threads == 7
    medium_slow = replace(vps, cpu_count=2, memory_available_mb=12_000)
    assert not plan_local_engine(medium_slow, "medium").allowed
    assert plan_local_engine(medium_slow, "medium", allow_slow_cpu=True).allowed
    gpu = replace(big, cuda_devices=1)
    assert plan_local_engine(gpu, "large-v3").device == "cuda"


# --- minutes -------------------------------------------------------------------------------------


def transcript_of(*texts: str) -> Transcript:
    return Transcript(
        "ru",
        len(texts) * 5_000,
        tuple(seg(i * 5_000, i * 5_000 + 4_000, text) for i, text in enumerate(texts)),
        "m",
        "m",
    )


def test_mock_extractor_spoken_forms_and_no_invented_assignees() -> None:
    transcript = transcript_of(
        "Коллеги, начинаем.",
        "Договорились перенести запуск на январь.",
        "Ольга, проверь договор до пятницы.",
        "Нужно подготовить отчет к 15.12.",
        "Поручение: обновить презентацию как можно скорее.",
        "Хорошо, подготовьте все до завтра.",
        "Вопрос: кто ведет проект?",
    )
    minutes = run(
        MockMinutesExtractor().extract(transcript, MinutesContext(meeting_date=date(2026, 12, 10)))
    )
    assert [d.text for d in minutes.decisions] == ["перенести запуск на январь."]
    items = [(a.assignee, a.due_date, a.due_text) for a in minutes.action_items]
    assert items == [
        ("Ольга", date(2026, 12, 11), "до пятницы"),  # 10.12.2026 is a Thursday
        (None, date(2026, 12, 15), "к 15.12"),
        (None, None, None),  # "как можно скорее" is not a deadline
        (None, date(2026, 12, 11), "завтра"),  # "Хорошо" is not a person
    ]
    assert minutes.open_questions == ["кто ведет проект?"]


def test_relative_deadlines_need_a_meeting_date() -> None:
    minutes = run(
        MockMinutesExtractor().extract(
            transcript_of("Ольга, проверь договор до пятницы."), MinutesContext()
        )
    )
    assert minutes.action_items[0].due_date is None
    assert minutes.action_items[0].due_text == "до пятницы"


def test_grounding_removes_unsupported_names_dates_and_sources() -> None:
    transcript = transcript_of(
        "Решение: бюджет утвержден.",
        "Марии нужно подготовить медиаплан до 12.12.",
        "Кто-то должен проверить цены.",
    )
    model_output = MeetingMinutes(
        summary="s",
        decisions=[
            Decision(text="бюджет утвержден", source_segments=[0, 99]),
            Decision(text="выдуманное решение", source_segments=[]),
        ],
        action_items=[
            ActionItem(
                text="медиаплан",
                assignee="Мария",
                due_date=date(2026, 12, 12),
                due_text="до 12.12",
                source_segments=[1],
            ),
            ActionItem(
                text="проверить цены",
                assignee="Иван",
                due_date=date(2026, 12, 20),
                due_text="до 20.12",
                source_segments=[2],
            ),
            ActionItem(text="фантазия", assignee="Петр", source_segments=[42]),
        ],
    )
    grounded = ground_minutes(model_output, transcript, MinutesContext(date(2026, 12, 10)))
    assert [(d.text, d.source_segments) for d in grounded.decisions] == [("бюджет утвержден", [0])]
    first, second = grounded.action_items
    assert (first.assignee, first.due_date) == ("Мария", date(2026, 12, 12))  # "Марии" matches
    # Without the meeting date the year of "до 12.12" is unknown: the wording stays, no date.
    undated = ground_minutes(model_output, transcript).action_items[0]
    assert (undated.due_text, undated.due_date) == ("до 12.12", None)
    assert (second.assignee, second.due_date, second.due_text) == (None, None, None)
    assert len(grounded.action_items) == 2


# --- media (real ffmpeg on synthetic audio) -----------------------------------------------------


def test_parse_probe_variants() -> None:
    info = parse_probe(
        {
            "streams": [
                {"codec_type": "video", "disposition": {"attached_pic": 1}},
                {"codec_type": "audio", "codec_name": "aac", "sample_rate": "44100", "channels": 2},
            ],
            "format": {"duration": "61.5"},
        }
    )
    assert (info.duration_ms, info.audio_codec, info.channels, info.has_video) == (
        61_500,
        "aac",
        2,
        False,
    )
    with pytest.raises(NoAudioError):
        parse_probe({"streams": [{"codec_type": "video"}], "format": {"duration": "3"}})
    with pytest.raises(NoAudioError):
        parse_probe({"streams": [{"codec_type": "audio"}], "format": {}})


@needs_ffmpeg
def test_probe_normalize_and_cut_synthetic_audio(tmp_path) -> None:
    source = write_wav(tmp_path / "stereo.wav", 3.0, rate=44_100, channels=2)
    tools = MediaTools()
    info = run(tools.probe(source))
    assert info.channels == 2 and info.sample_rate == 44_100 and 2_900 < info.duration_ms < 3_100
    normalized = run(tools.normalize(source, tmp_path / "n.flac"))
    probed = run(tools.probe(normalized))
    assert (probed.channels, probed.sample_rate, probed.audio_codec) == (1, 16_000, "flac")
    piece = run(tools.cut(normalized, tmp_path / "c.flac", 1_000, 2_000))
    assert 950 < run(tools.probe(piece)).duration_ms < 1_050


@needs_ffmpeg
def test_corrupted_file_is_rejected(tmp_path) -> None:
    broken = tmp_path / "broken.wav"
    broken.write_bytes(b"RIFF\x24\x08\x00\x00WAVEfmt " + b"\x13" * 200)
    with pytest.raises((TranscriptionRejectedError, NoAudioError)):
        run(MediaTools().probe(broken))


def test_missing_binary_and_cancel_and_timeout(tmp_path) -> None:
    with pytest.raises(TranscriptionUnavailableError, match="not installed"):
        run(MediaTools(ffprobe=str(tmp_path / "no-ffprobe")).probe(tmp_path / "x.wav"))
    tools = MediaTools()
    sleeper = [sys.executable, "-c", "import time; time.sleep(30)"]

    async def cancel_soon():
        cancel = CancellationToken()
        asyncio.get_running_loop().call_later(0.3, cancel.cancel, "cancelled")
        await tools._run(sleeper, cancel)

    started = time.monotonic()
    with pytest.raises(TranscriptionCancelledError):
        run(cancel_soon())
    with pytest.raises(MediaTimeoutError, match="timed out") as timed_out:
        run(tools._run(sleeper, None, timeout=0.5))
    assert timed_out.value.code == "media_timeout"  # permanent: not retried
    assert time.monotonic() - started < 5  # the process was killed, not awaited for 30 s


# --- pipeline ------------------------------------------------------------------------------------


def make_pipeline(tmp_path, **kwargs) -> TranscriptionPipeline:
    config = kwargs.pop(
        "config", PipelineConfig(chunk_ms=60_000, overlap_ms=2_000, limits=UploadLimits())
    )
    return TranscriptionPipeline(
        kwargs.pop("provider", MockTranscriptionProvider()),
        MediaTools(),
        work_root=tmp_path / "work",
        config=config,
        **kwargs,
    )


@needs_ffmpeg
def test_pipeline_end_to_end_with_chunks_and_minutes(tmp_path) -> None:
    source = write_wav(tmp_path / "meeting.wav", 70.0, rate=8_000)
    stages: list[tuple[ProcessingStage, int]] = []
    pipeline = make_pipeline(
        tmp_path, diarizer=MockDiarizer(window_ms=20_000), extractor=MockMinutesExtractor()
    )
    result = run(
        pipeline.run(
            JobSpec("j1", source, meeting_date=date(2026, 12, 10)),
            progress=lambda stage, percent: stages.append((stage, percent)),
        )
    )
    assert result.chunks == 2 and result.transcript.duration_ms == 70_000
    assert result.transcript.diarized and set(result.transcript.speakers) <= {"S1", "S2"}
    assert result.minutes is not None and len(result.minutes.action_items) == 2
    assert {"chunk_speakers_dropped"} <= set(result.warnings)
    percents = [percent for _, percent in stages]
    assert percents == sorted(percents) and stages[-1] == (ProcessingStage.DONE, 100)
    assert list((tmp_path / "work").iterdir()) == []  # temp files removed


@needs_ffmpeg
def test_pipeline_limits_and_degraded_steps(tmp_path) -> None:
    source = write_wav(tmp_path / "short.wav", 5.0)
    too_long = make_pipeline(
        tmp_path, config=PipelineConfig(limits=UploadLimits(max_duration_seconds=3))
    )
    with pytest.raises(TranscriptionTooLongError):
        run(too_long.run(JobSpec("j", source)))

    class BrokenExtractor:
        name = "broken"

        async def extract(self, transcript, context):
            raise ValueError("model returned invalid JSON")

    degraded = make_pipeline(
        tmp_path, diarizer=MockDiarizer(fail=True), extractor=BrokenExtractor()
    )
    result = run(degraded.run(JobSpec("j", source, diarize=False)))
    assert result.minutes is None and "minutes_invalid" in result.warnings

    class BudgetExhaustedExtractor:
        async def extract(self, transcript, context):
            raise MinutesBudgetError("The AI budget is exhausted.")

    limited = make_pipeline(tmp_path, extractor=BudgetExhaustedExtractor())
    result = run(limited.run(JobSpec("j", source)))
    assert result.transcript.provider == "mock" and result.transcript.duration_ms == 5000
    assert result.minutes is None and "minutes_ai_limit" in result.warnings

    class Unlabeled(MockTranscriptionProvider):
        async def transcribe(self, request, *, cancel=None, progress=None):
            return await super().transcribe(
                replace(request, diarize=False), cancel=cancel, progress=progress
            )

    diarize_failed = make_pipeline(tmp_path, provider=Unlabeled(), diarizer=MockDiarizer(fail=True))
    result = run(diarize_failed.run(JobSpec("j", source)))
    assert "diarization_failed" in result.warnings and not result.transcript.diarized
    no_diarizer = run(make_pipeline(tmp_path, provider=Unlabeled()).run(JobSpec("j", source)))
    assert "diarization_unavailable" in no_diarizer.warnings


@needs_ffmpeg
def test_pipeline_cancel_cleans_up(tmp_path) -> None:
    source = write_wav(tmp_path / "meeting.wav", 130.0, rate=8_000)
    cancel = CancellationToken()

    class CancelAfterFirstChunk(MockTranscriptionProvider):
        async def transcribe(self, request, *, cancel=None, progress=None):
            result = await super().transcribe(request, cancel=cancel, progress=progress)
            cancel.cancel("cancelled")
            return result

    pipeline = make_pipeline(tmp_path, provider=CancelAfterFirstChunk())
    with pytest.raises(TranscriptionCancelledError):
        run(pipeline.run(JobSpec("j", source), cancel=cancel))
    assert list((tmp_path / "work").iterdir()) == []


# --- worker --------------------------------------------------------------------------------------


@needs_ffmpeg
def test_worker_outcomes(tmp_path) -> None:
    source = write_wav(tmp_path / "meeting.wav", 10.0, rate=8_000)
    jobs = InMemoryJobSource()
    jobs.submit(JobSpec("ok", source))
    jobs.submit(JobSpec("cancel-me", source))
    jobs.submit(JobSpec("missing", tmp_path / "missing.wav"))
    jobs.cancelled.add("cancel-me")

    class SlowProvider(MockTranscriptionProvider):
        async def transcribe(self, request, *, cancel=None, progress=None):
            for _ in range(50):
                if cancel is not None:
                    cancel.raise_if_cancelled()
                await asyncio.sleep(0.02)
            return await super().transcribe(request, cancel=cancel, progress=progress)

    worker = TranscriptionWorker(
        jobs,
        make_pipeline(tmp_path, provider=SlowProvider(), extractor=MockMinutesExtractor()),
        WorkerConfig(cancel_poll_seconds=0.05),
    )

    async def drain():
        return [await worker.run_once() for _ in range(4)]

    outcomes = run(drain())
    assert outcomes == [JobOutcome.READY, JobOutcome.CANCELLED, JobOutcome.FAILED, None]
    assert jobs.results["ok"].transcript.segments
    assert jobs.failures["cancel-me"] == (JobOutcome.CANCELLED, "cancelled")
    assert jobs.failures["missing"][1] == "unsupported_format"
    assert any(stage is ProcessingStage.DONE for job, stage, _ in jobs.progress_log if job == "ok")


@needs_ffmpeg
def test_worker_timeout_retry_and_shutdown(tmp_path) -> None:
    source = write_wav(tmp_path / "meeting.wav", 4.0)

    class Hanging(MockTranscriptionProvider):
        async def transcribe(self, request, *, cancel=None, progress=None):
            while True:
                cancel.raise_if_cancelled()
                await asyncio.sleep(0.02)

    jobs = InMemoryJobSource()
    jobs.submit(JobSpec("slow", source))
    worker = TranscriptionWorker(
        jobs,
        make_pipeline(tmp_path, provider=Hanging()),
        WorkerConfig(job_timeout_seconds=0.3, cancel_poll_seconds=0.05),
    )
    assert run(worker.run_once()) is JobOutcome.FAILED
    assert jobs.failures["slow"] == (JobOutcome.FAILED, "timeout")

    jobs.submit(JobSpec("engine", source))
    flaky = TranscriptionWorker(
        jobs,
        make_pipeline(
            tmp_path,
            provider=MockTranscriptionProvider(fail_with=TranscriptionUnavailableError("busy")),
        ),
    )
    assert run(flaky.run_once()) is JobOutcome.RETRY

    jobs.submit(JobSpec("stopping", source))
    stopping = TranscriptionWorker(
        jobs, make_pipeline(tmp_path, provider=Hanging()), WorkerConfig(idle_sleep_seconds=0.05)
    )

    async def stop_soon():
        stop = asyncio.Event()
        asyncio.get_running_loop().call_later(0.3, stop.set)
        await stopping.run_forever(stop)

    run(stop_soon())
    assert jobs.failures["stopping"] == (JobOutcome.RETRY, "worker_shutdown")

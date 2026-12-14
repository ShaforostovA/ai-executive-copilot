"""RC8 design stage: upload validation, provider boundary, mock provider, minutes and API schemas."""

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from copilot_api.transcription.audio import (
    AudioFormat,
    AudioValidationError,
    UploadLimits,
    detect_format,
    pcm_bytes_per_hour,
    safe_display_name,
    validate_duration,
    validate_upload,
)
from copilot_api.transcription.minutes import (
    MINUTES_SYSTEM_PROMPT,
    MeetingMinutes,
    MinutesContext,
    MockMinutesExtractor,
    transcript_chunks,
)
from copilot_api.transcription.mock import MockTranscriptionProvider
from copilot_api.transcription.provider import (
    Transcript,
    TranscriptionRejectedError,
    TranscriptionRequest,
    TranscriptionUnavailableError,
    TranscriptSegment,
)
from copilot_api.transcription.schemas import (
    CapabilitiesView,
    RecordingCreate,
    RecordingStatus,
    RecordingView,
    SpeakerRename,
)
from copilot_api.transcription.settings import TranscriptionSettings

HEADS = {
    AudioFormat.WAV: b"RIFF\x24\x08\x00\x00WAVEfmt " + b"\x00" * 16,
    AudioFormat.MP3: b"ID3\x04\x00\x00\x00\x00\x00\x21" + b"\x00" * 16,
    AudioFormat.M4A: b"\x00\x00\x00\x20ftypM4A \x00\x00\x00\x00" + b"\x00" * 16,
    AudioFormat.OGG: b"OggS\x00\x02" + b"\x00" * 26,
    AudioFormat.FLAC: b"fLaC\x00\x00\x00\x22" + b"\x00" * 24,
    AudioFormat.WEBM: b"\x1a\x45\xdf\xa3\x9f\x42\x86\x81" + b"\x00" * 24,
}
NAMES = {
    AudioFormat.WAV: "meeting.wav",
    AudioFormat.MP3: "meeting.mp3",
    AudioFormat.M4A: "meeting.m4a",
    AudioFormat.OGG: "meeting.ogg",
    AudioFormat.FLAC: "meeting.flac",
    AudioFormat.WEBM: "meeting.webm",
}


@pytest.mark.parametrize("audio_format", list(AudioFormat))
def test_supported_formats_are_detected_by_content(audio_format: AudioFormat) -> None:
    head = HEADS[audio_format]
    assert detect_format(head) is audio_format
    assert validate_upload(NAMES[audio_format], head, 1024, UploadLimits()) is audio_format


def test_mp3_without_id3_frame_sync() -> None:
    assert detect_format(b"\xff\xfb\x90\x64" + b"\x00" * 8) is AudioFormat.MP3
    assert detect_format(b"\xff\xfd\x90\x64") is None  # Layer II is not accepted


@pytest.mark.parametrize(
    ("name", "head", "size", "code"),
    [
        ("meeting.wav", HEADS[AudioFormat.WAV], 0, "empty_file"),
        ("meeting.wav", HEADS[AudioFormat.WAV], 300 * 1024 * 1024, "file_too_large"),
        ("meeting.mp3", b"%PDF-1.7\n" + b"\x00" * 20, 1024, "unsupported_format"),
        ("meeting.exe", HEADS[AudioFormat.WAV], 1024, "unsupported_format"),
        ("meeting.mp3", HEADS[AudioFormat.WAV], 1024, "format_mismatch"),
        ("video.mp4", b"\x00\x00\x00\x20ftypqt  " + b"\x00" * 16, 1024, "unsupported_format"),
    ],
)
def test_upload_rejections(name: str, head: bytes, size: int, code: str) -> None:
    with pytest.raises(AudioValidationError) as raised:
        validate_upload(name, head, size, UploadLimits())
    assert raised.value.code == code


def test_duration_limit_and_planning_numbers() -> None:
    limits = UploadLimits(max_duration_seconds=3600)
    validate_duration(3599.5, limits)
    with pytest.raises(AudioValidationError, match="duration"):
        validate_duration(3601, limits)
    with pytest.raises(AudioValidationError):
        validate_duration(0, limits)
    assert pcm_bytes_per_hour() == 115_200_000


def test_display_name_is_sanitized() -> None:
    assert safe_display_name("..\\..\\C:\\secret\\<план>.m4a") == "план.m4a"
    assert safe_display_name(None) == "recording"
    assert len(safe_display_name("a" * 500 + ".wav")) == 120


def test_segments_and_transcript_invariants() -> None:
    with pytest.raises(ValueError):
        TranscriptSegment(start_ms=10, end_ms=5, text="x")
    with pytest.raises(ValueError):
        TranscriptSegment(start_ms=0, end_ms=5, text="x", confidence=1.5)
    with pytest.raises(ValueError):
        Transcript(
            language="ru",
            duration_ms=10,
            segments=(TranscriptSegment(5, 9, "b"), TranscriptSegment(0, 4, "a")),
            provider="t",
            model="t",
        )
    with pytest.raises(ValueError):
        Transcript("ru", 10, (TranscriptSegment(0, 20, "a"),), "t", "t")


def write_audio(tmp_path: Path, audio_format: AudioFormat = AudioFormat.WAV) -> Path:
    path = tmp_path / NAMES[audio_format]
    path.write_bytes(HEADS[audio_format] + b"\x00" * 4096)
    return path


def test_mock_provider_is_deterministic_and_diarized(tmp_path: Path) -> None:
    provider = MockTranscriptionProvider()
    path = write_audio(tmp_path)
    request = TranscriptionRequest(path, AudioFormat.WAV)
    first = asyncio.run(provider.transcribe(request))
    second = asyncio.run(provider.transcribe(request))
    assert first == second
    assert first.speakers == ["S1", "S2", "S3"] and first.diarized
    assert all(segment.end_ms <= first.duration_ms for segment in first.segments)
    assert provider.calls[0] == provider.calls[1] and len(provider.calls[0]) == 64
    plain = asyncio.run(
        provider.transcribe(TranscriptionRequest(path, AudioFormat.WAV, diarize=False))
    )
    assert plain.speakers == [] and not plain.diarized


def test_mock_provider_errors(tmp_path: Path) -> None:
    provider = MockTranscriptionProvider()
    bogus = tmp_path / "bogus.wav"
    bogus.write_bytes(b"not audio at all" * 10)
    with pytest.raises(TranscriptionRejectedError):
        asyncio.run(provider.transcribe(TranscriptionRequest(bogus, AudioFormat.WAV)))
    with pytest.raises(TranscriptionUnavailableError):
        asyncio.run(
            provider.transcribe(TranscriptionRequest(tmp_path / "missing.wav", AudioFormat.WAV))
        )
    with pytest.raises(TranscriptionRejectedError):
        asyncio.run(
            provider.transcribe(TranscriptionRequest(write_audio(tmp_path), AudioFormat.WAV, "de"))
        )
    failing = MockTranscriptionProvider(fail_with=TranscriptionUnavailableError("quota"))
    with pytest.raises(TranscriptionUnavailableError):
        asyncio.run(
            failing.transcribe(TranscriptionRequest(write_audio(tmp_path), AudioFormat.WAV))
        )


def test_mock_minutes_extracts_decisions_actions_and_due_dates(tmp_path: Path) -> None:
    transcript = asyncio.run(
        MockTranscriptionProvider().transcribe(
            TranscriptionRequest(write_audio(tmp_path), AudioFormat.WAV)
        )
    )
    minutes = asyncio.run(
        MockMinutesExtractor().extract(transcript, MinutesContext(meeting_date=date(2026, 12, 10)))
    )
    assert [d.text for d in minutes.decisions] == [
        "запуск переносим на 15 декабря, бюджет сокращаем на 10%.",
        "следующее совещание в понедельник в 10:00.",
    ]
    assert [(a.assignee, a.due_date) for a in minutes.action_items] == [
        ("Мария", date(2026, 12, 12)),
        ("Иван", date(2026, 12, 11)),
    ]
    assert all(a.source_segments for a in minutes.action_items)
    assert minutes.open_questions == ["нужен ли пресс-релиз до запуска? Обсудим в следующий раз."]
    no_date = asyncio.run(MockMinutesExtractor().extract(transcript, MinutesContext()))
    assert (
        no_date.action_items[0].due_date is None and no_date.action_items[0].due_text == "до 12.12"
    )
    MeetingMinutes.model_validate(minutes.model_dump(mode="json"))


def test_due_date_rolls_over_new_year() -> None:
    transcript = Transcript(
        "ru",
        5_000,
        (TranscriptSegment(0, 4_000, "Поручение: Олег, сдай отчет до 15.01", "S1"),),
        "t",
        "t",
    )
    minutes = asyncio.run(
        MockMinutesExtractor().extract(transcript, MinutesContext(meeting_date=date(2026, 12, 28)))
    )
    assert minutes.action_items[0].due_date == date(2027, 1, 15)


def test_transcript_chunks_keep_boundaries_and_global_indexes() -> None:
    segments = tuple(
        TranscriptSegment(
            i * 1000, i * 1000 + 900, f"фраза номер {i} " + "слово " * 30, f"S{i % 3 + 1}"
        )
        for i in range(60)
    )
    transcript = Transcript("ru", 61_000, segments, "t", "t")
    chunks = transcript_chunks(transcript, max_chars=2_000, overlap=1)
    assert len(chunks) > 1 and all(len(chunk) <= 2_000 for chunk in chunks)
    assert chunks[0].startswith("[0] 00:00:00 S1:")
    joined = "\n".join(chunks)
    assert all(f"[{i}] " in joined for i in range(60))
    first_last = chunks[0].splitlines()[-1].split("]")[0]
    assert chunks[1].splitlines()[0].startswith(first_last)  # overlap of one segment
    with pytest.raises(ValueError):
        transcript_chunks(transcript, max_chars=100)
    assert "недоверенные" in MINUTES_SYSTEM_PROMPT


def test_api_schemas_match_contract_examples() -> None:
    now = datetime(2026, 12, 10, 12, 0, tzinfo=UTC)
    with pytest.raises(ValidationError):
        RecordingCreate(title="Совещание")  # consent is mandatory
    with pytest.raises(ValidationError):
        RecordingCreate(title="Совещание", consent_confirmed=False)
    created = RecordingCreate(title="Совещание", consent_confirmed=True)
    assert created.language == "ru" and created.diarize
    view = RecordingView(
        recording_id=uuid4(),
        title="Совещание",
        file_name="meeting.m4a",
        audio_format=AudioFormat.M4A,
        size_bytes=18_500_000,
        duration_seconds=None,
        meeting_at=None,
        status=RecordingStatus.UPLOADED,
        stage="QUEUED",
        progress_percent=0,
        error=None,
        provider="mock",
        audio_retained_until=now,
        created_at=now,
        updated_at=now,
    )
    assert view.model_dump(mode="json")["status"] == "UPLOADED"
    with pytest.raises(ValidationError):
        SpeakerRename(names={str(i): "x" for i in range(21)})
    caps = CapabilitiesView(
        enabled=True,
        provider="mock",
        formats=list(AudioFormat),
        max_upload_mb=200,
        max_duration_minutes=180,
        diarization=True,
        audio_leaves_infrastructure=False,
        processor=None,
        audio_retention_hours=0,
    )
    assert caps.formats[0] == "wav"


def test_settings_defaults_and_production_guard() -> None:
    settings = TranscriptionSettings(_env_file=None)
    assert not settings.enabled and settings.audio_retention_hours == 0
    assert settings.limits().max_bytes == 200 * 1024 * 1024
    mock = TranscriptionSettings(_env_file=None, provider="mock")
    mock.ensure_allowed_for_environment("development")
    with pytest.raises(ValueError):
        mock.ensure_allowed_for_environment("production")

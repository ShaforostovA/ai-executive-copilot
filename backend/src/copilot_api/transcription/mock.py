"""Deterministic mock provider for local development and tests. No audio is decoded or sent anywhere.

The transcript is a fixed synthetic Russian meeting (marked DEMO) with three anonymous speakers,
decisions and action items, so the whole pipeline (job → transcript → minutes → UI) can be built
and tested without speech models, GPUs or external APIs.
"""

import hashlib

from copilot_api.transcription.audio import HEAD_BYTES, AudioFormat, detect_format
from copilot_api.transcription.provider import (
    CancellationToken,
    ProgressCallback,
    ProviderCapabilities,
    Transcript,
    TranscriptionRejectedError,
    TranscriptionRequest,
    TranscriptionUnavailableError,
    TranscriptSegment,
)

DEMO_SCRIPT: tuple[tuple[int, int, str, str], ...] = (
    (0, 6_500, "S1", "DEMO: Коллеги, начинаем еженедельное совещание по запуску продукта."),
    (6_800, 15_200, "S2", "DEMO: По маркетингу всё готово, ждём финальные цены от финансов."),
    (
        15_600,
        24_000,
        "S3",
        "DEMO: Цены будут, но бюджет на рекламу нужно сократить на десять процентов.",
    ),
    (24_300, 31_000, "S1", "Решение: запуск переносим на 15 декабря, бюджет сокращаем на 10%."),
    (31_400, 39_800, "S1", "Поручение: Мария, подготовь обновлённый медиаплан до 12.12."),
    (40_100, 46_000, "S2", "Принято, медиаплан будет до двенадцатого."),
    (46_300, 54_900, "S3", "Поручение: Иван, согласуй цены с отделом продаж до 11.12."),
    (55_200, 62_000, "S1", "Вопрос: нужен ли пресс-релиз до запуска? Обсудим в следующий раз."),
    (62_300, 66_000, "S1", "Решение: следующее совещание в понедельник в 10:00."),
)
DEMO_DURATION_MS = 66_500


class MockTranscriptionProvider:
    name = "mock"
    capabilities = ProviderCapabilities(
        formats=frozenset(AudioFormat),
        languages=frozenset({"ru"}),
        max_duration_seconds=3 * 60 * 60,
        max_bytes=200 * 1024 * 1024,
        diarization=True,
        runs_locally=True,
        sends_audio_to=None,
        notes=("Synthetic DEMO transcript; audio is not decoded.",),
    )

    def __init__(self, *, fail_with: Exception | None = None) -> None:
        self.fail_with = fail_with
        self.calls: list[str] = []  # SHA-256 of processed files, never the audio itself

    async def transcribe(
        self,
        request: TranscriptionRequest,
        *,
        cancel: CancellationToken | None = None,
        progress: ProgressCallback | None = None,
    ) -> Transcript:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if self.fail_with is not None:
            raise self.fail_with
        try:
            with request.audio_path.open("rb") as handle:
                head = handle.read(HEAD_BYTES)
                digest = hashlib.sha256(head)
                for chunk in iter(lambda: handle.read(1024 * 1024), b""):
                    digest.update(chunk)
        except OSError as error:
            raise TranscriptionUnavailableError("Audio file is not readable.") from error
        if detect_format(head) is None:
            raise TranscriptionRejectedError("Unsupported or corrupted audio.")
        if request.language not in self.capabilities.languages:
            raise TranscriptionRejectedError("Language is not supported by the mock provider.")
        self.calls.append(digest.hexdigest())
        # The DEMO script is cut to the audio length, so chunks of a long file get partial
        # scripts and the pipeline's merge logic is exercised with realistic timestamps.
        duration = request.duration_ms or DEMO_DURATION_MS
        segments: list[TranscriptSegment] = []
        for index, (start, end, speaker, text) in enumerate(DEMO_SCRIPT):
            if cancel is not None:
                cancel.raise_if_cancelled()
            if end > duration:
                break
            segments.append(
                TranscriptSegment(
                    start_ms=start,
                    end_ms=end,
                    text=text,
                    speaker=speaker if request.diarize else None,
                    confidence=0.95,
                )
            )
            if progress is not None:
                progress((index + 1) / len(DEMO_SCRIPT))
        return Transcript(
            language=request.language,
            duration_ms=duration,
            segments=tuple(segments),
            provider=self.name,
            model="mock-demo-v1",
            diarized=request.diarize,
        )

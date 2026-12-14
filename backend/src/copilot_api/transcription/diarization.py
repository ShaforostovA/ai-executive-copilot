"""Speaker separation boundary and assignment of anonymous speakers to transcript segments.

A diarizer returns time turns with engine labels for the whole normalized recording. Labels are
re-numbered "S1", "S2", … in order of first appearance. No voice embeddings are stored or
compared across recordings (that would be biometric identification, see the architecture doc);
names are assigned only by the owner. Planned engines: pyannote community-1 or the built-in
speaker separation of a cloud STT, both behind this interface.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from copilot_api.transcription.provider import (
    CancellationToken,
    Transcript,
    TranscriptionUnavailableError,
)


@dataclass(frozen=True)
class SpeakerTurn:
    start_ms: int
    end_ms: int
    speaker: str  # engine label, not a person

    def __post_init__(self) -> None:
        if self.start_ms < 0 or self.end_ms <= self.start_ms:
            raise ValueError("Speaker turn must have positive length.")


class SpeakerDiarizer(Protocol):
    name: str

    async def diarize(
        self,
        audio_path: Path,
        *,
        duration_ms: int,
        expected_speakers: int | None = None,
        cancel: CancellationToken | None = None,
    ) -> list[SpeakerTurn]: ...


class MockDiarizer:
    """Deterministic turns for tests: either given explicitly or alternating fixed windows."""

    name = "mock-diarizer"

    def __init__(
        self,
        turns: Sequence[SpeakerTurn] | None = None,
        *,
        window_ms: int = 15_000,
        speakers: int = 2,
        fail: bool = False,
    ) -> None:
        self.turns = list(turns) if turns is not None else None
        self.window_ms = window_ms
        self.speakers = speakers
        self.fail = fail

    async def diarize(
        self,
        audio_path: Path,
        *,
        duration_ms: int,
        expected_speakers: int | None = None,
        cancel: CancellationToken | None = None,
    ) -> list[SpeakerTurn]:
        if cancel is not None:
            cancel.raise_if_cancelled()
        if self.fail:
            raise TranscriptionUnavailableError("Diarization engine is not available.")
        if self.turns is not None:
            return [t for t in self.turns if t.start_ms < duration_ms]
        count = expected_speakers or self.speakers
        turns: list[SpeakerTurn] = []
        start = 0
        index = 0
        while start < duration_ms:
            end = min(start + self.window_ms, duration_ms)
            turns.append(SpeakerTurn(start, end, f"spk_{index % count}"))
            start = end
            index += 1
        return turns


def assign_speakers(
    transcript: Transcript, turns: Sequence[SpeakerTurn], *, min_overlap_ratio: float = 0.3
) -> Transcript:
    """Give each segment the speaker that overlaps it most; anonymize labels to S1, S2, …

    A segment overlapped by no turn (or by too little) stays without a speaker rather than
    getting a guessed one.
    """
    ordered = sorted(turns, key=lambda turn: turn.start_ms)
    labels: dict[str, str] = {}
    segments = []
    overlapping_speech = False
    for segment in transcript.segments:
        length = max(1, segment.end_ms - segment.start_ms)
        shares: dict[str, int] = {}
        for turn in ordered:
            if turn.start_ms >= segment.end_ms:
                break
            shared = min(segment.end_ms, turn.end_ms) - max(segment.start_ms, turn.start_ms)
            if shared > 0:
                shares[turn.speaker] = shares.get(turn.speaker, 0) + shared
        speaker = None
        if shares:
            best, best_share = max(shares.items(), key=lambda item: (item[1], -len(item[0])))
            if len([value for value in shares.values() if value / length >= 0.3]) > 1:
                overlapping_speech = True
            if best_share / length >= min_overlap_ratio:
                speaker = labels.setdefault(best, f"S{len(labels) + 1}")
        segments.append(replace(segment, speaker=speaker))
    warnings = list(transcript.warnings)
    if overlapping_speech and "overlapping_speech" not in warnings:
        warnings.append("overlapping_speech")
    return replace(
        transcript,
        segments=tuple(segments),
        diarized=bool(labels),
        warnings=tuple(warnings),
    )

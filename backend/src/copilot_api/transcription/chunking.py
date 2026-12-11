"""Splitting long recordings into overlapping chunks and assembling one transcript back.

Chunks bound memory and make progress/cancellation granular (a 3-hour meeting is 18 chunks of
10 minutes). Each chunk overlaps its neighbours so words at a cut are heard in full; when
merging, a segment is kept only by the chunk whose "own" interval contains its midpoint, which
removes the duplicates produced by the overlap.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from copilot_api.transcription.provider import Transcript, TranscriptSegment


@dataclass(frozen=True)
class ChunkPlan:
    index: int
    start_ms: int  # audio cut, including overlap
    end_ms: int
    own_from_ms: int  # interval this chunk is responsible for when merging
    own_until_ms: int

    @property
    def duration_ms(self) -> int:
        return self.end_ms - self.start_ms


def plan_chunks(duration_ms: int, chunk_ms: int, overlap_ms: int) -> list[ChunkPlan]:
    if duration_ms <= 0:
        raise ValueError("Duration must be positive.")
    if chunk_ms <= 0 or overlap_ms < 0 or overlap_ms * 2 >= chunk_ms:
        raise ValueError("Chunk must be positive and longer than twice the overlap.")
    plans: list[ChunkPlan] = []
    own_from = 0
    index = 0
    while own_from < duration_ms:
        own_until = min(own_from + chunk_ms, duration_ms)
        # Avoid a tiny tail chunk: merge a remainder shorter than the overlap into this one.
        if 0 < duration_ms - own_until <= overlap_ms:
            own_until = duration_ms
        plans.append(
            ChunkPlan(
                index=index,
                start_ms=max(0, own_from - overlap_ms),
                end_ms=min(duration_ms, own_until + overlap_ms),
                own_from_ms=own_from,
                own_until_ms=own_until,
            )
        )
        own_from = own_until
        index += 1
    return plans


def merge_chunks(
    plans: Sequence[ChunkPlan],
    transcripts: Sequence[Transcript],
    *,
    duration_ms: int,
    language: str,
) -> Transcript:
    """Offset chunk timestamps to the recording, drop overlap duplicates, keep order."""
    if len(plans) != len(transcripts) or not plans:
        raise ValueError("Every chunk plan needs exactly one transcript.")
    segments: list[TranscriptSegment] = []
    warnings: list[str] = []
    multiple = len(plans) > 1
    for plan, transcript in zip(plans, transcripts, strict=True):
        last = plan.index == len(plans) - 1
        for segment in transcript.segments:
            start = min(plan.start_ms + segment.start_ms, duration_ms)
            end = min(plan.start_ms + segment.end_ms, duration_ms)
            middle = (start + end) // 2
            inside = plan.own_from_ms <= middle < plan.own_until_ms or (
                last and middle == plan.own_until_ms
            )
            if not inside or not segment.text.strip():
                continue
            segments.append(
                TranscriptSegment(
                    start_ms=start,
                    end_ms=end,
                    text=segment.text.strip(),
                    # Engine speaker labels are only meaningful inside one chunk.
                    speaker=None if multiple else segment.speaker,
                    confidence=segment.confidence,
                )
            )
        warnings.extend(w for w in transcript.warnings if w not in warnings)
    if multiple and any(t.diarized for t in transcripts):
        warnings.append("chunk_speakers_dropped")
    segments.sort(key=lambda item: (item.start_ms, item.end_ms))
    first = transcripts[0]
    return Transcript(
        language=language,
        duration_ms=duration_ms,
        segments=tuple(segments),
        provider=first.provider,
        model=first.model,
        diarized=not multiple and first.diarized,
        warnings=tuple(warnings),
    )

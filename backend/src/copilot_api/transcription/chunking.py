"""Splitting long recordings into overlapping chunks and assembling one transcript back.

Chunks bound memory and make progress/cancellation granular (a 3-hour meeting is 18 chunks of
10 minutes). Each chunk overlaps its neighbours so words at a cut are heard in full; when
merging, a segment is kept only by the chunk whose "own" interval contains its midpoint, which
removes the duplicates produced by the overlap. A segment that straddles a cut can still be
heard partly by both neighbours; the repeated words at the start of the next chunk's first
segment are trimmed when they exactly repeat the end of the previous kept segment.
"""

import re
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
        first_in_chunk = True
        for segment in transcript.segments:
            # An engine may report times past the audio it was given; never outside this cut.
            limit = min(plan.end_ms, duration_ms)
            start = min(plan.start_ms + max(0, segment.start_ms), limit)
            end = max(start, min(plan.start_ms + segment.end_ms, limit))
            middle = (start + end) // 2
            inside = plan.own_from_ms <= middle < plan.own_until_ms or (
                last and middle == plan.own_until_ms
            )
            text = segment.text.strip()
            if not inside or not text:
                continue
            if first_in_chunk and segments and start < segments[-1].end_ms:
                text = trim_repeated_prefix(segments[-1].text, text)
                if not text:
                    first_in_chunk = False
                    continue
            first_in_chunk = False
            segments.append(
                TranscriptSegment(
                    start_ms=start,
                    end_ms=end,
                    text=text,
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


_WORD = re.compile(r"\w+", re.UNICODE)


def trim_repeated_prefix(previous: str, current: str, min_words: int = 2) -> str:
    """Drop the longest run (≥ `min_words`) of words that ends `previous` and starts `current`.

    Comparison ignores case and punctuation; the remainder of `current` keeps its own spelling.
    """
    before = [w.lower() for w in _WORD.findall(previous)]
    matches = list(_WORD.finditer(current))
    after = [m.group(0).lower() for m in matches]
    for size in range(min(len(before), len(after)), min_words - 1, -1):
        if before[-size:] == after[:size]:
            if size == len(after):
                return ""
            return current[matches[size].start() :].strip()
    return current

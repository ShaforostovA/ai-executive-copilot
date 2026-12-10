"""RC8.1 provider evaluation metrics: WER/CER for Russian, speaker attribution, real-time factor.

Used offline on a small consented or synthetic corpus to choose the STT provider; never on
production recordings. Pure functions without dependencies, so results are reproducible in CI.
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass

from copilot_api.transcription.provider import Transcript

_PUNCTUATION = re.compile(r"[^\w\s]", re.UNICODE)
_SPACES = re.compile(r"\s+")


def normalize_text(text: str) -> str:
    """Case, «ё»→«е», punctuation and whitespace do not count as recognition errors."""
    text = unicodedata.normalize("NFC", text).lower().replace("ё", "е")
    text = _PUNCTUATION.sub(" ", text.replace("_", " "))
    return _SPACES.sub(" ", text).strip()


def _edit_distance(reference: Sequence[str], hypothesis: Sequence[str]) -> int:
    previous = list(range(len(hypothesis) + 1))
    for i, ref_item in enumerate(reference, start=1):
        current = [i] + [0] * len(hypothesis)
        for j, hyp_item in enumerate(hypothesis, start=1):
            current[j] = min(
                previous[j] + 1,  # deletion
                current[j - 1] + 1,  # insertion
                previous[j - 1] + (ref_item != hyp_item),  # substitution
            )
        previous = current
    return previous[-1]


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref = normalize_text(reference).split()
    hyp = normalize_text(hypothesis).split()
    if not ref:
        return 0.0 if not hyp else 1.0
    return _edit_distance(ref, hyp) / len(ref)


def char_error_rate(reference: str, hypothesis: str) -> float:
    """More informative than WER for Russian morphology (endings, cases)."""
    ref = normalize_text(reference).replace(" ", "")
    hyp = normalize_text(hypothesis).replace(" ", "")
    if not ref:
        return 0.0 if not hyp else 1.0
    return _edit_distance(list(ref), list(hyp)) / len(ref)


def real_time_factor(processing_seconds: float, audio_seconds: float) -> float:
    """< 1 is faster than real time. Measured end-to-end, including upload and polling."""
    if audio_seconds <= 0:
        raise ValueError("Audio duration must be positive.")
    return processing_seconds / audio_seconds


@dataclass(frozen=True)
class ReferenceTurn:
    start_ms: int
    end_ms: int
    speaker: str


def speaker_attribution_accuracy(
    reference: Sequence[ReferenceTurn], transcript: Transcript
) -> float:
    """Share of reference speech time attributed to the right speaker after best label mapping.

    Labels are anonymous on both sides, so each hypothesis label is mapped greedily to the
    reference speaker it overlaps most. A simplified diarization metric for comparing providers;
    it ignores overlapped speech and is not a substitute for a full DER.
    """
    total = sum(turn.end_ms - turn.start_ms for turn in reference)
    if total <= 0:
        raise ValueError("Reference turns must cover some speech.")
    overlap: dict[tuple[str, str], int] = {}
    for segment in transcript.segments:
        if segment.speaker is None:
            continue
        for turn in reference:
            shared = min(segment.end_ms, turn.end_ms) - max(segment.start_ms, turn.start_ms)
            if shared > 0:
                key = (segment.speaker, turn.speaker)
                overlap[key] = overlap.get(key, 0) + shared
    mapping: dict[str, str] = {}
    used: set[str] = set()
    for (hyp, ref), _ in sorted(overlap.items(), key=lambda item: -item[1]):
        if hyp not in mapping and ref not in used:
            mapping[hyp] = ref
            used.add(ref)
    correct = sum(shared for (hyp, ref), shared in overlap.items() if mapping.get(hyp) == ref)
    return min(1.0, correct / total)


@dataclass(frozen=True)
class EvaluationResult:
    provider: str
    sample_id: str
    wer: float
    cer: float
    rtf: float
    speaker_accuracy: float | None
    cost_rub: float | None = None


def summarize(results: Sequence[EvaluationResult]) -> dict[str, dict[str, float]]:
    """Mean metrics per provider for the ADR decision table."""
    grouped: dict[str, list[EvaluationResult]] = {}
    for result in results:
        grouped.setdefault(result.provider, []).append(result)
    summary: dict[str, dict[str, float]] = {}
    for provider, items in grouped.items():
        row = {
            "samples": float(len(items)),
            "wer": sum(item.wer for item in items) / len(items),
            "cer": sum(item.cer for item in items) / len(items),
            "rtf": sum(item.rtf for item in items) / len(items),
        }
        speakers = [item.speaker_accuracy for item in items if item.speaker_accuracy is not None]
        if speakers:
            row["speaker_accuracy"] = sum(speakers) / len(speakers)
        costs = [item.cost_rub for item in items if item.cost_rub is not None]
        if costs:
            row["cost_rub"] = sum(costs)
        summary[provider] = {key: round(value, 4) for key, value in row.items()}
    return summary

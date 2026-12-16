"""RC8.1 evaluation metrics."""

import pytest

from copilot_api.transcription.evaluation import (
    EvaluationResult,
    ReferenceTurn,
    char_error_rate,
    normalize_text,
    real_time_factor,
    speaker_attribution_accuracy,
    summarize,
    word_error_rate,
)
from copilot_api.transcription.provider import Transcript, TranscriptSegment


def test_normalization_ignores_case_yo_and_punctuation() -> None:
    assert normalize_text("Ещё раз: Решение — ПРИНЯТО!") == "еще раз решение принято"
    assert word_error_rate("Ещё раз, решение принято.", "еще раз решение принято") == 0.0


def test_wer_and_cer() -> None:
    reference = "запуск переносим на пятнадцатое декабря"
    assert word_error_rate(reference, "запуск переносим на пятнадцатое декабря") == 0.0
    assert word_error_rate(reference, "запуск переносим пятнадцатое декабря") == pytest.approx(0.2)
    assert word_error_rate(reference, "запуск переносим на пятнадцатого декабря") == pytest.approx(
        0.2
    )
    # One wrong ending is a whole word for WER but a single character for CER.
    assert char_error_rate(reference, "запуск переносим на пятнадцатого декабря") == pytest.approx(
        2 / 35
    )
    assert word_error_rate("", "") == 0.0 and word_error_rate("", "лишнее") == 1.0


def test_real_time_factor() -> None:
    assert real_time_factor(30, 60) == 0.5
    with pytest.raises(ValueError):
        real_time_factor(1, 0)


def transcript(*segments: tuple[int, int, str | None]) -> Transcript:
    return Transcript(
        "ru",
        10_000,
        tuple(TranscriptSegment(start, end, "текст", speaker) for start, end, speaker in segments),
        "t",
        "t",
    )


def test_speaker_accuracy_maps_anonymous_labels() -> None:
    reference = [ReferenceTurn(0, 4_000, "anna"), ReferenceTurn(4_000, 10_000, "ivan")]
    swapped = transcript((0, 4_000, "S2"), (4_000, 10_000, "S1"))
    assert speaker_attribution_accuracy(reference, swapped) == 1.0
    merged = transcript((0, 10_000, "S1"))
    assert speaker_attribution_accuracy(reference, merged) == pytest.approx(0.6)
    unlabeled = transcript((0, 10_000, None))
    assert speaker_attribution_accuracy(reference, unlabeled) == 0.0
    with pytest.raises(ValueError):
        speaker_attribution_accuracy([], swapped)


def test_summary_per_provider() -> None:
    results = [
        EvaluationResult("salute", "s1", 0.1, 0.05, 0.2, 0.9, 12.0),
        EvaluationResult("salute", "s2", 0.2, 0.07, 0.3, None, 8.0),
        EvaluationResult("whisper", "s1", 0.15, 0.06, 0.8, 0.85),
    ]
    summary = summarize(results)
    assert summary["salute"] == {
        "samples": 2.0,
        "wer": 0.15,
        "cer": 0.06,
        "rtf": 0.25,
        "speaker_accuracy": 0.9,
        "cost_rub": 20.0,
    }
    assert "cost_rub" not in summary["whisper"]

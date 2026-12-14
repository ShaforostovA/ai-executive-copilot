import json
import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIRECTORY = Path(__file__).parents[1]
SCRIPT = BACKEND_DIRECTORY / "scripts" / "semantic_retrieval_benchmark.py"


def test_russian_retrieval_benchmark_pipeline_and_isolation() -> None:
    environment = {**os.environ, "PYTHONUTF8": "1"}
    completed = subprocess.run(
        [sys.executable, str(SCRIPT), "--k", "5", "--min-score", "0.15"],
        cwd=BACKEND_DIRECTORY,
        env=environment,
        check=True,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    report = json.loads(completed.stdout)
    assert report["evaluation_scope"] == "deterministic_mock_pipeline_not_real_semantic_quality"
    assert report["documents"] == 11
    assert report["queries"] == 11
    assert report["no_answer_queries"] == 3
    assert report["isolation_violations"] == 0
    assert 0 <= report["recall_at_k"] <= 1
    assert 0 <= report["mrr"] <= 1
    assert 0 <= report["precision_at_k"] <= 1
    assert 0 <= report["no_answer_false_positive_rate"] <= 1
    assert report["latency_ms"]["mean"] >= 0
    assert report["latency_ms"]["p95"] >= report["latency_ms"]["mean"]
    assert {result["category"] for result in report["query_results"]} >= {
        "согласования",
        "совещания",
        "дедлайны",
        "поручения",
        "производство",
        "нет ответа",
    }

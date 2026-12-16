import argparse
import asyncio
import json
import sys
from pathlib import Path

from semantic_retrieval_benchmark import run_benchmark

from copilot_api.infrastructure.semantic.sentence_transformers import (
    SemanticModelUnavailableError,
    SentenceTransformerEmbeddingProvider,
)

DEFAULT_CALIBRATION = (
    Path(__file__).parents[1] / "tests" / "fixtures" / "russian_retrieval_calibration.json"
)
DEFAULT_EVALUATION = Path(__file__).parents[1] / "tests" / "fixtures" / "russian_retrieval.json"
MODELS = {
    "intfloat/multilingual-e5-small": {
        "license": "mit",
        "dimension": 384,
        "weights_bytes": 470641600,
        "revision": "614241f622f53c4eeff9890bdc4f31cfecc418b3",
        "query_prefix": "query: ",
        "passage_prefix": "passage: ",
    },
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": {
        "license": "apache-2.0",
        "dimension": 384,
        "weights_bytes": 470641600,
        "query_prefix": "",
        "passage_prefix": "",
    },
}


async def evaluate_model(args: argparse.Namespace) -> dict:
    profile = MODELS[args.model]
    provider = SentenceTransformerEmbeddingProvider(
        args.model,
        profile["dimension"],
        query_prefix=profile["query_prefix"],
        passage_prefix=profile["passage_prefix"],
        allow_download=args.allow_download,
        batch_size=args.batch_size,
        threads=args.threads,
        revision=profile.get("revision", "1"),
    )
    candidates = []
    for step in range(2, 19):
        threshold = step / 20
        report = await run_benchmark(
            args.calibration,
            args.k,
            threshold,
            embeddings=provider,
            provider_name=args.model,
            evaluation_scope="local_sentence_transformer_calibration",
        )
        candidates.append((threshold, report))
    threshold, calibration = max(
        candidates,
        key=lambda item: (
            item[1]["no_answer_false_positive_rate"] == 0,
            item[1]["recall_at_k"],
            item[1]["mrr"],
            -item[1]["no_answer_false_positive_rate"],
        ),
    )
    evaluation = await run_benchmark(
        args.evaluation,
        args.k,
        threshold,
        embeddings=provider,
        provider_name=args.model,
        evaluation_scope="local_sentence_transformer_evaluation",
    )
    return {
        "status": "PASS",
        "model": args.model,
        "license": profile["license"],
        "dimension": profile["dimension"],
        "weights_bytes": profile["weights_bytes"],
        "model_revision": provider.model_info.revision,
        "model_fingerprint": provider.model_info.fingerprint,
        "threshold_selected_on": "russian_retrieval_calibration.json",
        "selected_threshold": threshold,
        "calibration": calibration,
        "evaluation": evaluation,
        "memory": _process_memory(),
    }


def _process_memory() -> dict:
    try:
        import psutil
    except ImportError:
        return {"peak_rss_bytes": None, "measurement": "psutil unavailable"}
    process = psutil.Process()
    current = process.memory_info().rss
    try:
        peak = process.memory_info_ex().peak_wset
    except AttributeError:
        peak = current
    return {"peak_rss_bytes": peak, "final_rss_bytes": current}


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Optional local multilingual embedding benchmark")
    parser.add_argument("--model", choices=sorted(MODELS), required=True)
    parser.add_argument("--calibration", type=Path, default=DEFAULT_CALIBRATION)
    parser.add_argument("--evaluation", type=Path, default=DEFAULT_EVALUATION)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--batch-size", type=int, default=8)
    parser.add_argument("--threads", type=int, default=1)
    parser.add_argument("--allow-download", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.k <= 20 or not 1 <= args.batch_size <= 64 or not 1 <= args.threads <= 4:
        parser.error("k must be 1..20, batch-size 1..64, threads 1..4")
    try:
        report = asyncio.run(evaluate_model(args))
    except SemanticModelUnavailableError as exc:
        report = {
            "status": "NOT_TESTED",
            "model": args.model,
            "reason": type(exc).__name__,
            "detail": str(exc),
        }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

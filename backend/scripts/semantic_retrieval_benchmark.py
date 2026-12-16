import argparse
import asyncio
import json
import math
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from copilot_api.infrastructure.semantic.local import InMemorySemanticSourceRepository
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.orchestration import SemanticIndexingService
from copilot_api.infrastructure.semantic.search import SemanticSearchService
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import SourceDetail

DEFAULT_FIXTURE = Path(__file__).parents[1] / "tests" / "fixtures" / "russian_retrieval.json"
TIMESTAMP = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)


async def run_benchmark(
    fixture_path: Path,
    k: int,
    min_score: float,
    embeddings=None,
    provider_name: str | None = None,
    evaluation_scope: str = "deterministic_mock_pipeline_not_real_semantic_quality",
) -> dict:
    fixture = json.loads(fixture_path.read_text(encoding="utf-8"))
    organization_id = UUID(fixture["organization_id"])
    owner_id = UUID(fixture["owner_id"])
    other_owner_id = UUID(fixture["other_owner_id"])
    other_organization_id = UUID(fixture["other_organization_id"])
    owner_map = {
        "primary": (organization_id, owner_id),
        "other": (organization_id, other_owner_id),
        "other_tenant": (other_organization_id, owner_id),
    }
    sources = [
        SourceDetail(
            source_id=UUID(document["source_id"]),
            tenant_id=owner_map[document["owner"]][0],
            owner_id=owner_map[document["owner"]][1],
            external_id=document["source_id"],
            source_type=document["source_type"],
            title=document["title"],
            content=document["content"],
            source_timestamp=TIMESTAMP,
            source_url=None,
            data_origin=DataOrigin.DEMO,
        )
        for document in fixture["documents"]
    ]
    repository = InMemorySemanticSourceRepository(sources)
    embeddings = embeddings or MockEmbeddingProvider()
    memory = SemanticMemoryService(embeddings, InMemoryVectorStore(dimension=embeddings.dimension))
    indexing = SemanticIndexingService(repository, memory, {})
    search = SemanticSearchService(repository, memory, min_score=min_score)

    isolation_violations = 0
    for tenant_id, principal_owner_id in owner_map.values():
        await indexing.index(tenant_id, principal_owner_id)
        for query in fixture["queries"]:
            results = await search.search(tenant_id, principal_owner_id, query["query"], limit=k)
            isolation_violations += sum(
                result.source.tenant_id != tenant_id or result.source.owner_id != principal_owner_id
                for result in results
            )

    started = time.perf_counter()
    await indexing.index(organization_id, owner_id, "rebuild")
    index_latency_ms = (time.perf_counter() - started) * 1000
    recall = 0.0
    reciprocal_rank = 0.0
    precision = 0.0
    answered_count = 0
    no_answer_count = 0
    no_answer_false_positives = 0
    latencies_ms = []
    query_results = []
    for query in fixture["queries"]:
        expected = set(query["expected_source_ids"])
        started = time.perf_counter()
        results = await search.search(organization_id, owner_id, query["query"], limit=k)
        elapsed_ms = (time.perf_counter() - started) * 1000
        latencies_ms.append(elapsed_ms)
        result_ids = [str(result.source.source_id) for result in results]
        relevant_positions = [
            index for index, source_id in enumerate(result_ids, 1) if source_id in expected
        ]
        if expected:
            answered_count += 1
            recall += bool(relevant_positions)
            precision += len(relevant_positions) / k
            reciprocal_rank += 1 / relevant_positions[0] if relevant_positions else 0.0
        else:
            no_answer_count += 1
            no_answer_false_positives += bool(results)
        query_results.append(
            {
                "query": query["query"],
                "category": query["category"],
                "expected_source_ids": sorted(expected),
                "result_source_ids": result_ids,
                "latency_ms": round(elapsed_ms, 3),
            }
        )

    sorted_latencies = sorted(latencies_ms)
    return {
        "evaluation_scope": evaluation_scope,
        "embedding_provider": provider_name or type(embeddings).__name__,
        "fixture": str(fixture_path),
        "k": k,
        "min_score": min_score,
        "documents": len(sources),
        "queries": len(fixture["queries"]),
        "recall_at_k": recall / answered_count,
        "mrr": reciprocal_rank / answered_count,
        "precision_at_k": precision / answered_count,
        "no_answer_queries": no_answer_count,
        "no_answer_false_positive_rate": no_answer_false_positives / no_answer_count,
        "no_answer_abstention_rate": 1 - no_answer_false_positives / no_answer_count,
        "latency_ms": {
            "mean": sum(latencies_ms) / len(latencies_ms),
            "p95": sorted_latencies[math.ceil(len(sorted_latencies) * 0.95) - 1],
            "max": max(latencies_ms),
            "incremental_rebuild": index_latency_ms,
        },
        "isolation_violations": isolation_violations,
        "query_results": query_results,
    }


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Synthetic Russian semantic pipeline benchmark")
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--min-score", type=float, default=0.15)
    args = parser.parse_args()
    if args.k < 1 or args.k > 20:
        parser.error("--k must be between 1 and 20")
    report = asyncio.run(run_benchmark(args.fixture, args.k, args.min_score))
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

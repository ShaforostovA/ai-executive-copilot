import asyncio
import json
import multiprocessing
from concurrent.futures import ProcessPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import UUID

import httpx
import pytest
from pydantic import SecretStr

from copilot_api.core.config import Settings
from copilot_api.infrastructure.gigachat.errors import GigaChatResponseError
from copilot_api.infrastructure.semantic.budget import (
    EmbeddingBudgetError,
    EmbeddingBudgetExceeded,
    FileEmbeddingBudget,
    InMemoryEmbeddingBudget,
)
from copilot_api.infrastructure.semantic.gigachat import GigaChatEmbeddingProvider
from copilot_api.infrastructure.semantic.interfaces import SemanticDocument
from copilot_api.infrastructure.semantic.qdrant import (
    QdrantVectorStore,
    VectorStoreConfigurationError,
)

TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("22222222-2222-4222-8222-222222222222")


def settings(**updates) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        gigachat_credentials=SecretStr("synthetic-credentials"),
        gigachat_embedding_dimension=2,
        gigachat_embedding_daily_request_limit=2,
        gigachat_embedding_batch_size=2,
        **updates,
    )


def oauth_response() -> httpx.Response:
    return httpx.Response(200, json={"access_token": "synthetic-token", "expires_at": 4102444800})


def embedding_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "data": [
                {"object": "embedding", "embedding": [0.2, 0.3], "index": 1},
                {"object": "embedding", "embedding": [0.1, 0.4], "index": 0},
            ],
            "model": "Embeddings",
        },
    )


@pytest.mark.asyncio
async def test_gigachat_embedding_contract_and_budget() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        if request.url.path == "/v1/embeddings":
            return embedding_response()
        raise AssertionError("Unexpected URL")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatEmbeddingProvider(
            settings().model_copy(update={"gigachat_embedding_daily_request_limit": 1}),
            client=client,
        )
        vectors = await provider.embed(["first", "second"])
        assert vectors == [[0.1, 0.4], [0.2, 0.3]]
        assert provider.dimension == 2
        with pytest.raises(EmbeddingBudgetExceeded):
            await provider.embed(["third"])

    embedding_calls = [request for request in requests if request.url.path == "/v1/embeddings"]
    assert len(embedding_calls) == 1
    payload = json.loads(embedding_calls[0].content)
    assert payload["model"] == "Embeddings"
    assert payload["input"] == ["first", "second"]


@pytest.mark.asyncio
async def test_embedding_401_retry_consumes_attempt_before_second_http() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        calls += 1
        return httpx.Response(401)

    settings_value = settings().model_copy(update={"gigachat_embedding_daily_request_limit": 1})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatEmbeddingProvider(settings_value, client=client)
        with pytest.raises(EmbeddingBudgetExceeded):
            await provider.embed(["synthetic"])
    assert calls == 1


@pytest.mark.asyncio
async def test_file_embedding_budget_persists_and_fails_closed(tmp_path) -> None:
    counter = tmp_path / "embedding.json"
    budget = FileEmbeddingBudget(counter, 2)
    await budget.consume()
    await budget.consume()
    with pytest.raises(EmbeddingBudgetExceeded):
        await FileEmbeddingBudget(counter, 2).consume()
    data = json.loads(counter.read_text(encoding="utf-8"))
    assert data["count"] == 2
    assert data["version"] == 1

    counter.write_text("corrupted", encoding="utf-8")
    with pytest.raises(EmbeddingBudgetError):
        await FileEmbeddingBudget(counter, 3).consume()


def document(source_id: str = "mail-1", source_type: str = "yandex_email") -> SemanticDocument:
    return SemanticDocument(
        organization_id=TENANT,
        owner_id=OWNER,
        source_id=source_id,
        source_type=source_type,
        content_hash="a" * 64,
        content="synthetic text",
        created_at=datetime(2026, 12, 14, tzinfo=UTC),
        updated_at=datetime(2026, 12, 14, tzinfo=UTC),
    )


@pytest.mark.asyncio
async def test_qdrant_http_contract_retry_and_tenant_filters() -> None:
    requests: list[httpx.Request] = []
    collection_attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal collection_attempts
        requests.append(request)
        if request.method == "GET" and request.url.path == "/collections/copilot":
            collection_attempts += 1
            if collection_attempts == 1:
                return httpx.Response(503)
            return httpx.Response(404)
        if request.method == "PUT" and request.url.path == "/collections/copilot":
            return httpx.Response(200, json={"result": True})
        if request.url.path.endswith("/index"):
            return httpx.Response(200, json={"result": True})
        if request.url.path.endswith("/points"):
            return httpx.Response(200, json={"result": True})
        if request.url.path.endswith("/query"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "points": [
                            {
                                "id": "point-id",
                                "score": 0.9,
                                "payload": {
                                    "index_key": "yandex_email:mail-1:",
                                    "source_id": "mail-1",
                                    "source_type": "yandex_email",
                                    "content_hash": "a" * 64,
                                },
                            }
                        ]
                    }
                },
            )
        if request.url.path.endswith("/scroll"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "points": [
                            {
                                "id": "point-id",
                                "payload": {
                                    "index_key": "yandex_email:mail-1:",
                                    "source_id": "mail-1",
                                    "source_type": "yandex_email",
                                    "content_hash": "a" * 64,
                                },
                            }
                        ],
                        "next_page_offset": None,
                    },
                },
            )
        if request.url.path.endswith("/delete"):
            return httpx.Response(200, json={"result": True})
        raise AssertionError(request.url.path)

    delays = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = QdrantVectorStore(
            "http://qdrant.test", "copilot", 2, client=client, sleeper=delays.append
        )
        await store.upsert([document()], [[0.1, 0.2]])
        result = await store.search(TENANT, OWNER, [0.1, 0.2], {"yandex_email"}, 1)
        hashes = await store.content_hashes(TENANT, OWNER)
        await store.delete(TENANT, OWNER)

    assert result[0].source_id == "mail-1"
    assert hashes == {document().index_key: "a" * 64}
    assert store.retry_count == 1
    assert delays == [0.05]
    assert collection_attempts == 2
    query = next(request for request in requests if request.url.path.endswith("/query"))
    query_payload = json.loads(query.content)
    must = query_payload["filter"]["must"]
    assert must[0]["match"]["value"] == str(TENANT)
    assert must[1]["match"]["value"] == str(OWNER)
    assert must[2]["match"]["any"] == ["yandex_email"]
    delete_payload = json.loads(
        next(request for request in requests if request.url.path.endswith("/delete")).content
    )
    assert "source_id" not in str(delete_payload)


@pytest.mark.asyncio
async def test_qdrant_existing_collection_dimension_mismatch() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"result": {"config": {"params": {"vectors": {"size": 4, "distance": "Cosine"}}}}},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = QdrantVectorStore("http://qdrant.test", "copilot", 2, client=client)
        with pytest.raises(VectorStoreConfigurationError):
            await store.upsert([document()], [[0.1, 0.2]])


@pytest.mark.asyncio
async def test_embedding_retry_batching_and_concurrency_limit() -> None:
    active = 0
    max_active = 0
    attempts = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, max_active, attempts
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        payload = json.loads(request.content)
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        if payload["input"] == ["retry"]:
            attempts += 1
            if attempts == 1:
                return httpx.Response(503)
        return httpx.Response(
            200,
            json={
                "data": [
                    {"object": "embedding", "embedding": [0.1, 0.2], "index": index}
                    for index, _ in enumerate(payload["input"])
                ]
            },
        )

    settings_value = settings().model_copy(
        update={
            "gigachat_embedding_daily_request_limit": 10,
            "gigachat_embedding_batch_size": 1,
            "gigachat_embedding_max_concurrent": 1,
            "gigachat_embedding_retry_base_seconds": 0.05,
            "gigachat_embedding_retry_max_seconds": 0.05,
        }
    )
    delays = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatEmbeddingProvider(settings_value, client=client, sleeper=delays.append)
        first, second = await asyncio.gather(
            provider.embed(["first", "retry"]),
            provider.embed(["third"]),
        )

    assert first == [[0.1, 0.2], [0.1, 0.2]]
    assert second == [[0.1, 0.2]]
    assert max_active == 1
    assert attempts == 2
    assert provider.retry_count == 1
    assert delays == [0.05]


@pytest.mark.asyncio
async def test_embedding_configured_dimension_mismatch_is_rejected() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v2/oauth":
            return oauth_response()
        return httpx.Response(
            200,
            json={"data": [{"object": "embedding", "embedding": [0.1], "index": 0}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = GigaChatEmbeddingProvider(settings(), client=client)
        with pytest.raises(GigaChatResponseError, match="dimension mismatch"):
            await provider.embed(["synthetic"])


def _consume_budget_in_process(counter_path: str) -> bool:
    try:
        asyncio.run(FileEmbeddingBudget(Path(counter_path), 2).consume())
    except EmbeddingBudgetExceeded:
        return False
    return True


def test_file_embedding_budget_is_shared_across_processes(tmp_path) -> None:
    counter = tmp_path / "shared-embedding-budget.json"
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=4, mp_context=context) as executor:
        results = list(executor.map(_consume_budget_in_process, [str(counter)] * 4))
    assert results.count(True) == 2
    assert results.count(False) == 2
    assert json.loads(counter.read_text(encoding="utf-8"))["count"] == 2


@pytest.mark.asyncio
async def test_qdrant_scroll_uses_nested_pagination_offset() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "result": {"config": {"params": {"vectors": {"size": 2, "distance": "Cosine"}}}}
                },
            )
        if request.url.path.endswith("/index"):
            return httpx.Response(200, json={"result": True})
        payload = json.loads(request.content)
        if payload["offset"] is None:
            return httpx.Response(
                200,
                json={
                    "result": {
                        "points": [
                            {
                                "id": "point-1",
                                "payload": {
                                    "index_key": "yandex_email:mail-1:",
                                    "content_hash": "a" * 64,
                                },
                            }
                        ],
                        "next_page_offset": "point-1",
                    }
                },
            )
        assert payload["offset"] == "point-1"
        return httpx.Response(
            200,
            json={
                "result": {
                    "points": [
                        {
                            "id": "point-2",
                            "payload": {
                                "index_key": "yandex_email:mail-2:",
                                "content_hash": "b" * 64,
                            },
                        }
                    ],
                    "next_page_offset": None,
                }
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = QdrantVectorStore("http://qdrant.test", "copilot", 2, client=client)
        assert await store.content_hashes(TENANT, OWNER) == {
            "yandex_email:mail-1:": "a" * 64,
            "yandex_email:mail-2:": "b" * 64,
        }


@pytest.mark.asyncio
async def test_qdrant_concurrency_limit() -> None:
    active = 0
    max_active = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, max_active
        if request.method == "GET":
            return httpx.Response(
                200,
                json={
                    "result": {"config": {"params": {"vectors": {"size": 2, "distance": "Cosine"}}}}
                },
            )
        if request.url.path.endswith("/index") or request.url.path.endswith("/points"):
            return httpx.Response(200, json={"result": True})
        active += 1
        max_active = max(max_active, active)
        await asyncio.sleep(0.01)
        active -= 1
        return httpx.Response(200, json={"result": {"points": []}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = QdrantVectorStore(
            "http://qdrant.test", "copilot", 2, client=client, max_concurrent=1
        )
        await store.upsert([document()], [[0.1, 0.2]])
        await asyncio.gather(*(store.search(TENANT, OWNER, [0.1, 0.2], set(), 1) for _ in range(3)))
    assert max_active == 1


@pytest.mark.asyncio
async def test_qdrant_empty_source_delete_is_noop() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        raise AssertionError("Empty delete must not issue HTTP requests")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = QdrantVectorStore("http://qdrant.test", "copilot", 2, client=client)
        await store.delete(TENANT, OWNER, set())
    assert requests == []


@pytest.mark.asyncio
async def test_in_memory_embedding_budget_resets_on_utc_date_change() -> None:
    now = [datetime(2026, 12, 14, 23, 59, tzinfo=UTC)]
    budget = InMemoryEmbeddingBudget(1, clock=lambda: now[0])
    await budget.consume()
    with pytest.raises(EmbeddingBudgetExceeded):
        await budget.consume()

    now[0] += timedelta(minutes=2)
    await budget.consume()
    assert budget.count == 1

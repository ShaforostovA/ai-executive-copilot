from uuid import UUID

import httpx
import pytest

from copilot_api.core.config import Settings
from copilot_api.infrastructure.semantic.interfaces import EmbeddingModelInfo
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.qdrant import (
    QdrantVectorStore,
    VectorStoreConfigurationError,
)
from copilot_api.infrastructure.semantic.service import SemanticMemoryService


def test_model_fingerprint_tracks_revision_dimension_and_index_schema() -> None:
    base = EmbeddingModelInfo(
        provider="sentence-transformers",
        model="intfloat/multilingual-e5-small",
        revision="revision-1",
        dimension=384,
    )
    assert base.fingerprint != base.model_copy(update={"revision": "revision-2"}).fingerprint
    assert base.fingerprint != base.model_copy(update={"dimension": 768}).fingerprint
    assert base.fingerprint != base.model_copy(update={"index_schema_version": 2}).fingerprint


def test_semantic_service_rejects_mixed_embedding_models() -> None:
    with pytest.raises(ValueError, match="fingerprint mismatch"):
        SemanticMemoryService(
            MockEmbeddingProvider(),
            InMemoryVectorStore(model_fingerprint="different-model"),
        )


def test_startup_reconciliation_never_silently_spends_external_embedding_budget() -> None:
    with pytest.raises(ValueError, match="restricted to mock embeddings"):
        Settings(
            _env_file=None,
            semantic_enabled=True,
            semantic_reconcile_on_startup=True,
            semantic_use_mock_providers=False,
        )
    Settings(
        _env_file=None,
        semantic_enabled=True,
        semantic_reconcile_on_startup=True,
        semantic_use_mock_providers=True,
    )


def test_e5_is_local_only_and_production_downloads_are_forbidden() -> None:
    with pytest.raises(ValueError, match="must not run on the VPS"):
        Settings(_env_file=None, environment="production", semantic_embedding_provider="e5_small")
    with pytest.raises(ValueError, match="downloads are forbidden"):
        Settings(_env_file=None, environment="production", semantic_e5_allow_download=True)


@pytest.mark.asyncio
async def test_qdrant_creates_and_validates_model_metadata() -> None:
    metadata_checks = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal metadata_checks
        if request.method == "GET" and request.url.path == "/collections/copilot":
            return httpx.Response(404)
        if request.url.path.endswith("/index"):
            return httpx.Response(200, json={"result": True})
        if request.method == "GET" and "/points/" in request.url.path:
            metadata_checks += 1
            if metadata_checks == 1:
                return httpx.Response(404)
            return httpx.Response(
                200,
                json={"result": {"payload": {"embedding_fingerprint": "other-model"}}},
            )
        if request.url.path.endswith("/scroll"):
            return httpx.Response(200, json={"result": {"points": [], "next_page_offset": None}})
        return httpx.Response(200, json={"result": True})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = QdrantVectorStore(
            "http://qdrant.test",
            "copilot",
            2,
            client=client,
            model_fingerprint="model-v1",
        )
        await store.content_hashes(
            UUID("11111111-1111-4111-8111-111111111111"),
            UUID("22222222-2222-4222-8222-222222222222"),
        )
        mismatched = QdrantVectorStore(
            "http://qdrant.test",
            "copilot",
            2,
            client=client,
            model_fingerprint="model-v2",
        )
        with pytest.raises(VectorStoreConfigurationError, match="fingerprint mismatch"):
            await mismatched.content_hashes(
                UUID("11111111-1111-4111-8111-111111111111"),
                UUID("22222222-2222-4222-8222-222222222222"),
            )


@pytest.mark.asyncio
async def test_qdrant_rejects_legacy_vectors_without_model_fingerprint() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == "/collections/copilot":
            return httpx.Response(
                200,
                json={
                    "result": {"config": {"params": {"vectors": {"size": 2, "distance": "Cosine"}}}}
                },
            )
        if request.url.path.endswith("/index"):
            return httpx.Response(200, json={"result": True})
        if request.method == "GET" and "/points/" in request.url.path:
            return httpx.Response(404)
        if request.url.path.endswith("/scroll"):
            return httpx.Response(
                200,
                json={
                    "result": {
                        "points": [{"id": "legacy-point", "payload": {}}],
                        "next_page_offset": None,
                    }
                },
            )
        raise AssertionError(request.url.path)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        store = QdrantVectorStore(
            "http://qdrant.test",
            "copilot",
            2,
            client=client,
            model_fingerprint="model-v1",
        )
        with pytest.raises(VectorStoreConfigurationError, match="legacy vectors"):
            await store.content_hashes(
                UUID("11111111-1111-4111-8111-111111111111"),
                UUID("22222222-2222-4222-8222-222222222222"),
            )

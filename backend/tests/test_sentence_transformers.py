import sys

import pytest

from copilot_api.infrastructure.semantic.sentence_transformers import (
    SemanticModelUnavailableError,
    SentenceTransformerEmbeddingProvider,
)


def test_optional_model_unavailable_without_explicit_download() -> None:
    with pytest.raises(SemanticModelUnavailableError):
        SentenceTransformerEmbeddingProvider("intfloat/multilingual-e5-small", 384)


@pytest.mark.asyncio
async def test_query_and_passage_prefixes_and_dimension(monkeypatch) -> None:
    calls = []

    class FakeTorch:
        @staticmethod
        def set_num_threads(threads: int) -> None:
            calls.append(("threads", threads))

    class FakeVectors:
        def __init__(self, values) -> None:
            self.values = values

        def tolist(self):
            return self.values

    class FakeSentenceTransformer:
        def __init__(self, model_name: str, **kwargs) -> None:
            self.model_name = model_name
            self.kwargs = kwargs

        def encode(self, texts, **kwargs):
            calls.append((texts, kwargs))
            return FakeVectors([[0.1] * 384 for _ in texts])

    monkeypatch.setitem(sys.modules, "torch", FakeTorch)
    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        type("FakeModule", (), {"SentenceTransformer": FakeSentenceTransformer}),
    )
    provider = SentenceTransformerEmbeddingProvider(
        "intfloat/multilingual-e5-small",
        384,
        query_prefix="query: ",
        passage_prefix="passage: ",
    )
    assert provider._model.kwargs["local_files_only"] is True
    await provider.embed(["document"])
    await provider.embed_query("question")
    assert calls[0] == ("threads", 1)
    assert calls[1][0] == ["passage: document"]
    assert calls[2][0] == ["query: question"]


@pytest.mark.asyncio
async def test_e5_worker_starts_lazily_and_stops(monkeypatch) -> None:
    class FakeTorch:
        @staticmethod
        def set_num_threads(threads: int) -> None:
            return None

    class FakeVectors:
        def tolist(self):
            return [[0.1] * 384]

    class FakeSentenceTransformer:
        def __init__(self, model_name: str, **kwargs) -> None:
            self.kwargs = kwargs

        def encode(self, texts, **kwargs):
            return FakeVectors()

    monkeypatch.setitem(sys.modules, "torch", FakeTorch)
    monkeypatch.setitem(
        sys.modules,
        "sentence_transformers",
        type("FakeModule", (), {"SentenceTransformer": FakeSentenceTransformer}),
    )
    from copilot_api.core.config import Settings
    from copilot_api.infrastructure.semantic.sentence_transformers import (
        SentenceTransformerEmbeddingWorker,
    )

    worker = SentenceTransformerEmbeddingWorker(
        Settings(_env_file=None, environment="test", semantic_embedding_provider="e5_small")
    )
    assert worker._provider is None
    assert (await worker.embed_query("question"))[0] == 0.1
    assert worker._provider is not None
    assert worker._provider._model.kwargs["revision"] == "614241f622f53c4eeff9890bdc4f31cfecc418b3"
    await worker.aclose()
    assert worker._provider is None

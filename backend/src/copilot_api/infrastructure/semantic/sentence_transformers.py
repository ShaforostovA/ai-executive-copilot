import asyncio

from copilot_api.infrastructure.semantic.interfaces import EmbeddingModelInfo, EmbeddingProvider


class SemanticModelUnavailableError(Exception):
    pass


class SentenceTransformerEmbeddingProvider(EmbeddingProvider):
    def __init__(
        self,
        model_name: str,
        dimension: int,
        *,
        query_prefix: str = "",
        passage_prefix: str = "",
        device: str = "cpu",
        allow_download: bool = False,
        batch_size: int = 8,
        threads: int = 1,
        revision: str = "1",
        index_schema_version: int = 1,
    ) -> None:
        try:
            import torch
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise SemanticModelUnavailableError(
                "Optional sentence-transformers benchmark dependencies are unavailable."
            ) from exc
        self._dimension = dimension
        self._model_info = EmbeddingModelInfo(
            provider="sentence-transformers",
            model=model_name,
            revision=revision,
            dimension=dimension,
            index_schema_version=index_schema_version,
        )
        self.query_prefix = query_prefix
        self.passage_prefix = passage_prefix
        self.batch_size = batch_size
        torch.set_num_threads(threads)
        try:
            self._model = SentenceTransformer(
                model_name,
                device=device,
                revision=None if revision == "1" else revision,
                local_files_only=not allow_download,
            )
        except Exception as exc:
            raise SemanticModelUnavailableError(
                "Local embedding model is unavailable; explicit --allow-download is required."
            ) from exc

    @property
    def model_info(self) -> EmbeddingModelInfo:
        return self._model_info

    @property
    def dimension(self) -> int:
        return self._dimension

    async def embed(self, texts: list[str]) -> list[list[float]]:
        return await self._encode(texts, self.passage_prefix)

    async def embed_query(self, text: str) -> list[float]:
        return (await self._encode([text], self.query_prefix))[0]

    async def _encode(self, texts: list[str], prefix: str) -> list[list[float]]:
        if not texts:
            return []
        vectors = await asyncio.to_thread(
            self._model.encode,
            [f"{prefix}{text}" for text in texts],
            normalize_embeddings=True,
            batch_size=self.batch_size,
            show_progress_bar=False,
        )
        result = vectors.tolist()
        if any(len(vector) != self.dimension for vector in result):
            raise ValueError("SentenceTransformer embedding dimension mismatch")
        return result


class SentenceTransformerEmbeddingWorker(EmbeddingProvider):
    def __init__(self, settings) -> None:
        self.settings = settings
        self._provider = None

    @property
    def dimension(self) -> int:
        return self.settings.semantic_e5_model_dimension

    @property
    def model_info(self) -> EmbeddingModelInfo:
        return EmbeddingModelInfo(
            provider="sentence-transformers",
            model=self.settings.semantic_e5_model_name,
            revision=self.settings.semantic_e5_model_revision,
            dimension=self.dimension,
            index_schema_version=self.settings.semantic_e5_index_schema_version,
        )

    async def start(self) -> None:
        if self._provider is None:
            self._provider = SentenceTransformerEmbeddingProvider(
                self.settings.semantic_e5_model_name,
                self.dimension,
                query_prefix="query: ",
                passage_prefix="passage: ",
                device=self.settings.semantic_e5_device,
                allow_download=self.settings.semantic_e5_allow_download,
                batch_size=self.settings.semantic_e5_batch_size,
                threads=self.settings.semantic_e5_threads,
                revision=self.settings.semantic_e5_model_revision,
                index_schema_version=self.settings.semantic_e5_index_schema_version,
            )

    async def stop(self) -> None:
        self._provider = None

    async def aclose(self) -> None:
        await self.stop()

    async def embed(self, texts: list[str]) -> list[list[float]]:
        await self.start()
        return await self._provider.embed(texts)

    async def embed_query(self, text: str) -> list[float]:
        await self.start()
        return await self._provider.embed_query(text)

"""Offline regression using only generated Russian speech and disposable Docker resources."""

import asyncio
import hashlib
import os
import subprocess
import tempfile
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path

PHRASE = (
    "Протокол встречи. Мария подготовит отчёт к двадцать пятому декабря "
    "две тысячи двадцать шестого года. Согласовали бюджет проекта."
)
REVISION = "614241f622f53c4eeff9890bdc4f31cfecc418b3"


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def recognize(audio):
    import ctranslate2
    import psutil
    from faster_whisper import WhisperModel

    print("Visible CUDA devices", ctranslate2.get_cuda_device_count())
    started = time.monotonic()
    model = WhisperModel(
        os.environ["WHISPER_MODEL_DIR"],
        device="cpu",
        compute_type="int8",
        cpu_threads=2,
        local_files_only=True,
    )
    print(model.model.device, model.model.compute_type, "load seconds", time.monotonic() - started)
    for _ in range(2):
        started = time.monotonic()
        result, info = model.transcribe(str(audio), language="ru", beam_size=1, vad_filter=True)
        segments = list(result)
        elapsed = time.monotonic() - started
        print(
            "duration, seconds, RTF, RSS",
            info.duration,
            elapsed,
            elapsed / info.duration,
            psutil.Process().memory_info().rss,
        )
    if not segments:
        raise RuntimeError("No speech detected")
    print("Reference", PHRASE)
    for segment in segments:
        print(segment.start, segment.text)
    return segments


async def search(segments, port):
    from copilot_api.infrastructure.semantic.interfaces import SemanticDocument
    from copilot_api.infrastructure.semantic.qdrant import QdrantVectorStore
    from copilot_api.infrastructure.semantic.sentence_transformers import (
        SentenceTransformerEmbeddingProvider,
    )
    from copilot_api.infrastructure.semantic.service import SemanticMemoryService

    model = SentenceTransformerEmbeddingProvider(
        "intfloat/multilingual-e5-small",
        384,
        query_prefix="query: ",
        passage_prefix="passage: ",
        batch_size=1,
        revision=REVISION,
    )
    tenant, owner = uuid.uuid4(), uuid.uuid4()
    now = datetime.now(UTC)
    docs = [
        SemanticDocument(
            organization_id=tenant,
            owner_id=owner,
            source_type="meeting_segment",
            source_id="synthetic",
            segment_id=str(i),
            start_time=s.start,
            end_time=s.end,
            content=s.text,
            content_hash=hashlib.sha256(s.text.encode()).hexdigest(),
            created_at=now,
            updated_at=now,
        )
        for i, s in enumerate(segments)
    ]
    print("E5", REVISION, model.dimension, model.model_info.fingerprint)
    async with QdrantVectorStore(
        f"http://127.0.0.1:{port}", "synthetic", 384, model_fingerprint=model.model_info.fingerprint
    ) as store:
        service = SemanticMemoryService(model, store)
        question = "Кто подготовит отчёт и когда?"
        if await service.index(docs) != len(docs) or await service.index(docs):
            raise RuntimeError("Unexpected index count")
        if await service.search(tenant, uuid.uuid4(), question):
            raise RuntimeError("Owner isolation failure")

        async def first():
            hit = (await service.search(tenant, owner, question))[0]
            doc = docs[int(hit.segment_id)]
            if hit.content_hash != doc.content_hash or hit.start_time != doc.start_time:
                raise RuntimeError("Incorrect citation")
            print("Citation", hit.start_time, hit.score, doc.content)
            return hit.segment_id

        before = await first()
        if await service.rebuild(docs) != len(docs) or await first() != before:
            raise RuntimeError("Rebuild changed the result")
        await service.delete(tenant, owner)
        if await service.search(tenant, owner, question):
            raise RuntimeError("Deleted content returned")


def main():
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1")
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        (root / "phrase.txt").write_text(PHRASE, encoding="utf-8")
        docker(
            "run",
            "--pull=never",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{root}:/probe",
            "copilot-linux-test:v1",
            "espeak-ng",
            "-v",
            "ru",
            "-s",
            "135",
            "-f",
            "/probe/phrase.txt",
            "-w",
            "/probe/ru.wav",
        )
        segments = recognize(root / "ru.wav")
    container = docker(
        "run", "--pull=never", "--rm", "-d", "-p", "127.0.0.1::6333", "qdrant/qdrant:v1.20.2"
    )
    try:
        port = int(docker("port", container, "6333").split(":")[-1])
        asyncio.run(search(segments, port))
    finally:
        docker("stop", container)


if __name__ == "__main__":
    main()

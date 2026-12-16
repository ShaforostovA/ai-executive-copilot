import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from copilot_api.infrastructure.semantic.indexing_jobs import (
    IndexingJob,
    IndexingJobStatus,
    IndexingOperation,
    InMemoryIndexingJobRepository,
)
from copilot_api.infrastructure.semantic.mock import InMemoryVectorStore, MockEmbeddingProvider
from copilot_api.infrastructure.semantic.processor import SemanticIndexingJobProcessor
from copilot_api.infrastructure.semantic.qdrant import VectorStoreTemporaryError
from copilot_api.infrastructure.semantic.service import SemanticMemoryService
from copilot_api.services.indexing_worker import (
    IndexingRunOutcome,
    IndexingTemporaryError,
    IndexingWorker,
)

NOW = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
TENANT = UUID("11111111-1111-4111-8111-111111111111")
OWNER = UUID("22222222-2222-4222-8222-222222222222")


def job(
    operation: IndexingOperation = IndexingOperation.UPSERT,
    content_hash: str = "a" * 64,
    source_id: str = "recording-1",
) -> IndexingJob:
    return IndexingJob(
        job_id=uuid4(),
        organization_id=TENANT,
        owner_id=OWNER,
        source_type="transcript_segment",
        source_id=source_id,
        operation=operation,
        content_hash=content_hash,
        next_attempt_at=NOW,
        created_at=NOW,
        updated_at=NOW,
    )


@pytest.mark.asyncio
async def test_enqueue_idempotency_concurrent_claim_and_complete() -> None:
    repository = InMemoryIndexingJobRepository()
    first = await repository.enqueue(job())
    repeated = await repository.enqueue(job())
    assert repeated.job_id == first.job_id
    assert len(repository.jobs) == 1

    leased, other = await asyncio.gather(
        repository.claim("worker-1", NOW),
        repository.claim("worker-2", NOW),
    )
    assert leased is not None
    assert other is None
    assert leased.attempts == 1
    assert await repository.complete(leased.job_id, "worker-1", NOW, lease_token=leased.lease_token)
    assert not await repository.complete(
        leased.job_id, "worker-1", NOW, lease_token=leased.lease_token
    )

    completed = await repository.enqueue(job())
    assert completed.job_id == first.job_id
    assert len(repository.jobs) == 1


@pytest.mark.asyncio
async def test_lease_recovery_and_retry_backoff() -> None:
    repository = InMemoryIndexingJobRepository()
    leased = await repository.claim("missing-worker", NOW)
    assert leased is None
    original = await repository.enqueue(job())
    leased = await repository.claim("worker-1", NOW)
    assert await repository.heartbeat(
        original.job_id,
        "worker-1",
        NOW + timedelta(seconds=10),
        lease_token=leased.lease_token,
    )

    recovered = await repository.claim("worker-1", NOW + timedelta(seconds=311))
    assert recovered.attempts == 2
    assert recovered.lease_token != leased.lease_token
    assert not await repository.heartbeat(
        original.job_id,
        "worker-1",
        NOW + timedelta(seconds=311),
        lease_token=leased.lease_token,
    )
    assert not await repository.complete(
        original.job_id, "worker-1", NOW, lease_token=leased.lease_token
    )
    assert await repository.complete(
        original.job_id, "worker-1", NOW, lease_token=recovered.lease_token
    )

    class TemporaryFailureProcessor:
        def __init__(self) -> None:
            self.calls = 0

        async def upsert(self, job):
            self.calls += 1
            if self.calls == 1:
                raise IndexingTemporaryError("synthetic temporary error")

        async def delete(self, job):
            return None

    processor = TemporaryFailureProcessor()
    worker = IndexingWorker(repository, processor, backoff=lambda _: 5, clock=lambda: NOW)
    retry_job = await repository.enqueue(job(content_hash="b" * 64, source_id="recording-2"))
    assert await worker.run_once("worker-1", NOW) == IndexingRunOutcome.RETRY
    stored = await repository.get(retry_job.job_id)
    assert stored.status == IndexingJobStatus.RETRY
    assert stored.next_attempt_at == NOW + timedelta(seconds=5)
    assert (
        await worker.run_once("worker-1", NOW + timedelta(seconds=5))
        == IndexingRunOutcome.SUCCEEDED
    )


@pytest.mark.asyncio
async def test_stale_upsert_cannot_restore_deleted_source() -> None:
    repository = InMemoryIndexingJobRepository()
    started = asyncio.Event()
    release = asyncio.Event()

    class BlockingProcessor:
        def __init__(self) -> None:
            self.vector_present = False
            self.deletes = 0

        async def upsert(self, job):
            started.set()
            await release.wait()
            self.vector_present = True

        async def delete(self, job):
            self.deletes += 1
            self.vector_present = False

    processor = BlockingProcessor()
    await repository.enqueue(job())
    stale_worker = IndexingWorker(repository, processor, clock=lambda: NOW)
    task = asyncio.create_task(stale_worker.run_once("stale-worker", NOW))
    await asyncio.wait_for(started.wait(), timeout=1)

    await repository.enqueue(job(operation=IndexingOperation.DELETE))
    delete_worker = IndexingWorker(repository, processor, clock=lambda: NOW)
    assert await delete_worker.run_once("delete-worker", NOW) == IndexingRunOutcome.SUCCEEDED

    release.set()
    assert await asyncio.wait_for(task, timeout=1) == IndexingRunOutcome.STALE
    assert not processor.vector_present
    assert processor.deletes == 2


@pytest.mark.asyncio
async def test_real_processor_maps_temporary_store_failure_to_retry() -> None:
    class TemporarilyUnavailableStore(InMemoryVectorStore):
        def __init__(self) -> None:
            super().__init__()
            self.failures = 0

        async def delete(self, tenant_id, owner_id, source_ids=None) -> None:
            if self.failures == 0:
                self.failures += 1
                raise VectorStoreTemporaryError("synthetic Qdrant outage")
            await super().delete(tenant_id, owner_id, source_ids)

    store = TemporarilyUnavailableStore()
    processor = SemanticIndexingJobProcessor(
        None,
        SemanticMemoryService(MockEmbeddingProvider(), store),
    )
    repository = InMemoryIndexingJobRepository()
    queued = await repository.enqueue(job(operation=IndexingOperation.DELETE))
    worker = IndexingWorker(repository, processor, backoff=lambda _: 5, clock=lambda: NOW)
    assert await worker.run_once("worker-1", NOW) == IndexingRunOutcome.RETRY
    assert (await repository.get(queued.job_id)).next_attempt_at == NOW + timedelta(seconds=5)
    assert (
        await worker.run_once("worker-1", NOW + timedelta(seconds=5))
        == IndexingRunOutcome.SUCCEEDED
    )
    assert store.failures == 1


@pytest.mark.asyncio
async def test_long_embedding_job_renews_lease_and_stops_on_lease_loss() -> None:
    class RenewingRepository(InMemoryIndexingJobRepository):
        def __init__(self) -> None:
            super().__init__()
            self.renewals = 0

        async def heartbeat(self, job_id, worker_id, now, lease_seconds=300, *, lease_token):
            self.renewals += 1
            return await super().heartbeat(
                job_id, worker_id, now, lease_seconds, lease_token=lease_token
            )

    class SlowProcessor:
        def __init__(self) -> None:
            self.started = asyncio.Event()
            self.release = asyncio.Event()
            self.finished = False

        async def upsert(self, job):
            self.started.set()
            await self.release.wait()
            self.finished = True

        async def delete(self, job):
            return None

    repository = RenewingRepository()
    await repository.enqueue(job())
    processor = SlowProcessor()
    worker = IndexingWorker(
        repository,
        processor,
        heartbeat_interval_seconds=0.01,
        clock=lambda: NOW,
    )
    task = asyncio.create_task(worker.run_once("worker-1", NOW))
    await asyncio.wait_for(processor.started.wait(), timeout=1)
    for _ in range(100):
        if repository.renewals >= 2:
            break
        await asyncio.sleep(0.01)
    processor.release.set()
    assert await asyncio.wait_for(task, timeout=1) == IndexingRunOutcome.SUCCEEDED
    assert repository.renewals >= 2
    assert processor.finished

    lost_repository = RenewingRepository()
    await lost_repository.enqueue(job(source_id="lease-lost"))
    lost_processor = SlowProcessor()

    async def lose_lease(*args, **kwargs):
        return False

    lost_repository.heartbeat = lose_lease
    lost_worker = IndexingWorker(
        lost_repository,
        lost_processor,
        heartbeat_interval_seconds=0.01,
        clock=lambda: NOW,
    )
    assert (
        await asyncio.wait_for(lost_worker.run_once("worker-1", NOW), timeout=1)
        == IndexingRunOutcome.STALE
    )
    assert not lost_processor.finished


@pytest.mark.asyncio
async def test_expired_lease_cannot_complete_or_discard_recoverable_job() -> None:
    repository = InMemoryIndexingJobRepository()
    queued = await repository.enqueue(job())
    current = [NOW]

    class ExpiringProcessor:
        async def upsert(self, job):
            current[0] = NOW + timedelta(seconds=301)

        async def delete(self, job):
            raise AssertionError("No newer delete exists")

    worker = IndexingWorker(repository, ExpiringProcessor(), clock=lambda: current[0])
    assert await worker.run_once("worker-1", NOW) == IndexingRunOutcome.STALE
    stored = await repository.get(queued.job_id)
    assert stored.status == IndexingJobStatus.LEASED
    assert stored.lease_owner == "worker-1"

    recovered = await repository.claim("worker-2", current[0])
    assert recovered is not None and recovered.attempts == 2
    assert await repository.complete(
        recovered.job_id, "worker-2", current[0], lease_token=recovered.lease_token
    )

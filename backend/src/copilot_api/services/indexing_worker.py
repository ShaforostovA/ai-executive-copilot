from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import Protocol

from copilot_api.infrastructure.semantic.indexing_jobs import (
    IndexingJob,
    IndexingJobRepository,
    IndexingOperation,
)


class IndexingTemporaryError(Exception):
    pass


class IndexingRunOutcome(StrEnum):
    SUCCEEDED = "SUCCEEDED"
    RETRY = "RETRY"
    FAILED = "FAILED"
    STALE = "STALE"


class IndexingJobProcessor(Protocol):
    async def upsert(self, job: IndexingJob) -> None:
        pass

    async def delete(self, job: IndexingJob) -> None:
        pass


class IndexingWorker:
    def __init__(
        self,
        repository: IndexingJobRepository,
        processor: IndexingJobProcessor,
        backoff: Callable[[int], float] | None = None,
    ) -> None:
        self.repository = repository
        self.processor = processor
        self.backoff = backoff or (lambda attempt: min(1800.0, 30.0 * (2 ** (attempt - 1))))

    async def run_once(
        self, worker_id: str, now: datetime | None = None
    ) -> IndexingRunOutcome | None:
        now = now or datetime.now(UTC)
        job = await self.repository.claim(worker_id, now)
        if job is None:
            return None
        if not await self.repository.is_current(job):
            return await self._discard_stale(job, worker_id, now)
        try:
            if job.operation == IndexingOperation.UPSERT:
                await self.processor.upsert(job)
            else:
                await self.processor.delete(job)
        except IndexingTemporaryError:
            if job.attempts < job.max_attempts:
                next_attempt = now + timedelta(seconds=self.backoff(job.attempts))
                if await self.repository.retry(job.job_id, worker_id, next_attempt, now):
                    return IndexingRunOutcome.RETRY
            if await self.repository.fail(job.job_id, worker_id, now):
                return IndexingRunOutcome.FAILED
            return IndexingRunOutcome.STALE
        except Exception:
            if await self.repository.fail(job.job_id, worker_id, now):
                return IndexingRunOutcome.FAILED
            return IndexingRunOutcome.STALE
        if not await self.repository.is_current(job):
            return await self._discard_stale(job, worker_id, now)
        if await self.repository.complete(job.job_id, worker_id, now):
            return IndexingRunOutcome.SUCCEEDED
        return await self._discard_stale(job, worker_id, now)

    async def _discard_stale(
        self,
        job: IndexingJob,
        worker_id: str,
        now: datetime,
    ) -> IndexingRunOutcome:
        if job.operation == IndexingOperation.UPSERT and await self.repository.is_deleted_since(
            job
        ):
            await self.processor.delete(job)
        await self.repository.discard(job.job_id, worker_id, now)
        return IndexingRunOutcome.STALE

import asyncio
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


class _LeaseLost(Exception):
    pass


class IndexingWorker:
    def __init__(
        self,
        repository: IndexingJobRepository,
        processor: IndexingJobProcessor,
        backoff: Callable[[int], float] | None = None,
        heartbeat_interval_seconds: float = 60,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        if heartbeat_interval_seconds <= 0:
            raise ValueError("Heartbeat interval must be positive")
        self.repository = repository
        self.processor = processor
        self.backoff = backoff or (lambda attempt: min(1800.0, 30.0 * (2 ** (attempt - 1))))
        self.heartbeat_interval_seconds = heartbeat_interval_seconds
        self.clock = clock or (lambda: datetime.now(UTC))

    async def run_once(
        self, worker_id: str, now: datetime | None = None
    ) -> IndexingRunOutcome | None:
        now = now or self.clock()
        job = await self.repository.claim(worker_id, now)
        if job is None:
            return None
        if job.lease_token is None:
            raise RuntimeError("Claimed indexing job has no lease token")
        if not await self.repository.is_current(job):
            return await self._discard_stale(job, worker_id, now)
        try:
            await self._process_with_heartbeat(job, worker_id)
        except _LeaseLost:
            return await self._discard_stale(job, worker_id, self.clock())
        except IndexingTemporaryError:
            finished_at = self.clock()
            if job.attempts < job.max_attempts:
                next_attempt = finished_at + timedelta(seconds=self.backoff(job.attempts))
                if await self.repository.retry(
                    job.job_id,
                    worker_id,
                    next_attempt,
                    finished_at,
                    lease_token=job.lease_token,
                ):
                    return IndexingRunOutcome.RETRY
            if await self.repository.fail(
                job.job_id, worker_id, finished_at, lease_token=job.lease_token
            ):
                return IndexingRunOutcome.FAILED
            return IndexingRunOutcome.STALE
        except Exception:
            if await self.repository.fail(
                job.job_id, worker_id, self.clock(), lease_token=job.lease_token
            ):
                return IndexingRunOutcome.FAILED
            return IndexingRunOutcome.STALE
        finished_at = self.clock()
        if not await self.repository.is_current(job):
            return await self._discard_stale(job, worker_id, finished_at)
        if await self.repository.complete(
            job.job_id, worker_id, finished_at, lease_token=job.lease_token
        ):
            return IndexingRunOutcome.SUCCEEDED
        return await self._discard_stale(job, worker_id, finished_at)

    async def _process_with_heartbeat(self, job: IndexingJob, worker_id: str) -> None:
        processing = asyncio.create_task(self._apply(job))
        heartbeat = asyncio.create_task(self._renew_lease(job, worker_id))
        try:
            done, _ = await asyncio.wait(
                {processing, heartbeat}, return_when=asyncio.FIRST_COMPLETED
            )
            if processing in done:
                await processing
                return
            await heartbeat
            raise _LeaseLost
        finally:
            for task in (processing, heartbeat):
                task.cancel()
            await asyncio.gather(processing, heartbeat, return_exceptions=True)

    async def _apply(self, job: IndexingJob) -> None:
        if job.operation == IndexingOperation.UPSERT:
            await self.processor.upsert(job)
        else:
            await self.processor.delete(job)

    async def _renew_lease(self, job: IndexingJob, worker_id: str) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval_seconds)
            if not await self.repository.heartbeat(
                job.job_id,
                worker_id,
                self.clock(),
                lease_token=job.lease_token,
            ):
                return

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
        await self.repository.discard(job.job_id, worker_id, now, lease_token=job.lease_token)
        return IndexingRunOutcome.STALE

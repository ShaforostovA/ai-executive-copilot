from datetime import datetime, timedelta
from enum import StrEnum
from typing import Protocol
from uuid import UUID, uuid4

from pydantic import BaseModel, ConfigDict, Field


class IndexingOperation(StrEnum):
    UPSERT = "UPSERT"
    DELETE = "DELETE"


class IndexingJobStatus(StrEnum):
    QUEUED = "QUEUED"
    LEASED = "LEASED"
    RETRY = "RETRY"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"


class IndexingJob(BaseModel):
    model_config = ConfigDict(extra="forbid")

    job_id: UUID = Field(default_factory=uuid4)
    organization_id: UUID
    owner_id: UUID
    source_type: str
    source_id: str
    operation: IndexingOperation
    content_hash: str
    generation: int = 0
    status: IndexingJobStatus = IndexingJobStatus.QUEUED
    attempts: int = 0
    max_attempts: int = Field(default=3, ge=1, le=10)
    next_attempt_at: datetime
    lease_owner: str | None = None
    lease_token: UUID | None = None
    lease_until: datetime | None = None
    created_at: datetime
    updated_at: datetime

    @property
    def source_key(self) -> tuple[UUID, UUID, str, str]:
        return self.organization_id, self.owner_id, self.source_type, self.source_id


class IndexingJobRepository(Protocol):
    async def enqueue(self, job: IndexingJob) -> IndexingJob:
        pass

    async def claim(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int = 300,
    ) -> IndexingJob | None:
        pass

    async def heartbeat(
        self,
        job_id: UUID,
        worker_id: str,
        now: datetime,
        lease_seconds: int = 300,
        *,
        lease_token: UUID,
    ) -> bool:
        pass

    async def is_current(self, job: IndexingJob) -> bool:
        pass

    async def is_deleted_since(self, job: IndexingJob) -> bool:
        pass

    async def complete(
        self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID
    ) -> bool:
        pass

    async def retry(
        self,
        job_id: UUID,
        worker_id: str,
        next_attempt_at: datetime,
        now: datetime,
        *,
        lease_token: UUID,
    ) -> bool:
        pass

    async def fail(self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID) -> bool:
        pass

    async def discard(
        self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID
    ) -> bool:
        pass

    async def get(self, job_id: UUID) -> IndexingJob | None:
        pass


class InMemoryIndexingJobRepository:
    def __init__(self) -> None:
        self.jobs: dict[UUID, IndexingJob] = {}
        self.active_by_source: dict[tuple[UUID, UUID, str, str], UUID] = {}
        self.generations: dict[tuple[UUID, UUID, str, str], int] = {}

    async def enqueue(self, job: IndexingJob) -> IndexingJob:
        key = job.source_key
        active_id = self.active_by_source.get(key)
        if active_id is not None:
            active = self.jobs[active_id]
            if active.operation == job.operation and active.content_hash == job.content_hash:
                return active.model_copy(deep=True)
        else:
            completed = [
                existing
                for existing in self.jobs.values()
                if existing.source_key == key
                and existing.operation == job.operation
                and existing.content_hash == job.content_hash
                and existing.status == IndexingJobStatus.SUCCEEDED
                and existing.generation == self.generations.get(key)
            ]
            if completed:
                return max(completed, key=lambda existing: existing.generation).model_copy(
                    deep=True
                )
        generation = self.generations.get(key, 0) + 1
        self.generations[key] = generation
        stored = job.model_copy(update={"generation": generation}, deep=True)
        self.jobs[stored.job_id] = stored
        self.active_by_source[key] = stored.job_id
        return stored.model_copy(deep=True)

    async def claim(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int = 300,
    ) -> IndexingJob | None:
        candidates = sorted(
            (
                job
                for job in self.jobs.values()
                if (
                    job.status in {IndexingJobStatus.QUEUED, IndexingJobStatus.RETRY}
                    and job.next_attempt_at <= now
                )
                or (
                    job.status == IndexingJobStatus.LEASED
                    and job.lease_until is not None
                    and job.lease_until < now
                )
            ),
            key=lambda job: (job.next_attempt_at, job.created_at),
        )
        for job in candidates:
            if job.attempts >= job.max_attempts:
                job.status = IndexingJobStatus.FAILED
                job.updated_at = now
                self.active_by_source.pop(job.source_key, None)
                continue
            job.attempts += 1
            job.status = IndexingJobStatus.LEASED
            job.lease_owner = worker_id
            job.lease_token = uuid4()
            job.lease_until = now + timedelta(seconds=lease_seconds)
            job.updated_at = now
            return job.model_copy(deep=True)
        return None

    async def heartbeat(
        self,
        job_id: UUID,
        worker_id: str,
        now: datetime,
        lease_seconds: int = 300,
        *,
        lease_token: UUID,
    ) -> bool:
        job = self.jobs.get(job_id)
        if (
            job is None
            or job.status != IndexingJobStatus.LEASED
            or job.lease_owner != worker_id
            or job.lease_token != lease_token
            or job.lease_until is None
            or job.lease_until < now
            or self.active_by_source.get(job.source_key) != job.job_id
        ):
            return False
        job.lease_until = now + timedelta(seconds=lease_seconds)
        job.updated_at = now
        return True

    async def is_current(self, job: IndexingJob) -> bool:
        current = self.jobs.get(job.job_id)
        if current is None or self.active_by_source.get(job.source_key) != job.job_id:
            return False
        return (
            current.generation == self.generations.get(job.source_key)
            and current.lease_owner == job.lease_owner
            and current.lease_token == job.lease_token
        )

    async def is_deleted_since(self, job: IndexingJob) -> bool:
        active_id = self.active_by_source.get(job.source_key)
        if active_id is None:
            latest = self._latest_terminal(job.source_key)
            return latest is not None and latest.operation == IndexingOperation.DELETE
        active = self.jobs[active_id]
        return active.generation > job.generation and active.operation == IndexingOperation.DELETE

    async def complete(
        self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None or not self._can_finish(job, worker_id, now, lease_token):
            return False
        job.status = IndexingJobStatus.SUCCEEDED
        job.lease_owner = None
        job.lease_token = None
        job.lease_until = None
        job.updated_at = now
        self.active_by_source.pop(job.source_key, None)
        return True

    async def retry(
        self,
        job_id: UUID,
        worker_id: str,
        next_attempt_at: datetime,
        now: datetime,
        *,
        lease_token: UUID,
    ) -> bool:
        job = self.jobs.get(job_id)
        if job is None or not self._can_finish(job, worker_id, now, lease_token):
            return False
        job.status = IndexingJobStatus.RETRY
        job.next_attempt_at = next_attempt_at
        job.lease_owner = None
        job.lease_token = None
        job.lease_until = None
        job.updated_at = now
        return True

    async def fail(self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID) -> bool:
        job = self.jobs.get(job_id)
        if job is None or not self._can_finish(job, worker_id, now, lease_token):
            return False
        job.status = IndexingJobStatus.FAILED
        job.lease_owner = None
        job.lease_token = None
        job.lease_until = None
        job.updated_at = now
        self.active_by_source.pop(job.source_key, None)
        return True

    async def discard(
        self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID
    ) -> bool:
        job = self.jobs.get(job_id)
        if (
            job is None
            or job.status != IndexingJobStatus.LEASED
            or job.lease_owner != worker_id
            or job.lease_token != lease_token
            or job.generation == self.generations.get(job.source_key)
        ):
            return False
        job.status = IndexingJobStatus.SUCCEEDED
        job.lease_owner = None
        job.lease_token = None
        job.lease_until = None
        job.updated_at = now
        if self.active_by_source.get(job.source_key) == job.job_id:
            self.active_by_source.pop(job.source_key, None)
        return True

    async def get(self, job_id: UUID) -> IndexingJob | None:
        job = self.jobs.get(job_id)
        return job.model_copy(deep=True) if job is not None else None

    def _can_finish(
        self, job: IndexingJob, worker_id: str, now: datetime, lease_token: UUID
    ) -> bool:
        return (
            job.status == IndexingJobStatus.LEASED
            and job.lease_owner == worker_id
            and job.lease_token == lease_token
            and job.lease_until is not None
            and job.lease_until >= now
            and self.active_by_source.get(job.source_key) == job.job_id
            and job.generation == self.generations.get(job.source_key)
        )

    def _latest_terminal(self, key) -> IndexingJob | None:
        terminal = [
            job
            for job in self.jobs.values()
            if job.source_key == key and job.status == IndexingJobStatus.SUCCEEDED
        ]
        if not terminal:
            return None
        return max(terminal, key=lambda job: job.generation)

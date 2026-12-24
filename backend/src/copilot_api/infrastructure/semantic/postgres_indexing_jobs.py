from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.infrastructure.semantic.indexing_jobs import (
    IndexingJob,
    IndexingJobStatus,
    IndexingOperation,
)
from copilot_api.infrastructure.semantic.models import (
    SemanticIndexJobRecord,
    SemanticSourceGeneration,
)

_ACTIVE_STATUSES = (
    IndexingJobStatus.QUEUED.value,
    IndexingJobStatus.LEASED.value,
    IndexingJobStatus.RETRY.value,
)


class PostgresIndexingJobRepository:
    def __init__(
        self, session: AsyncSession, *, manage_transactions: bool = False, policy_settings=None
    ) -> None:
        self.policy_settings = policy_settings
        self.session = session
        self.manage_transactions = manage_transactions

    @asynccontextmanager
    async def _transaction(self) -> AsyncIterator[None]:
        if self.manage_transactions and self.session.in_transaction():
            await self.session.commit()
        if self.session.in_transaction():
            yield
        else:
            async with self.session.begin():
                yield

    async def enqueue(self, job: IndexingJob) -> IndexingJob:
        async with self._transaction():
            active = await self._active(job)
            if active is not None and (
                active.operation == job.operation and active.content_hash == job.content_hash
            ):
                return active
            completed = await self._completed_current(job)
            if completed is not None:
                return completed
            generation = await self._next_generation(job)
            active = await self._active(job)
            if active is not None:
                if active.operation == job.operation and active.content_hash == job.content_hash:
                    return active
                await self.session.execute(
                    update(SemanticIndexJobRecord)
                    .where(
                        SemanticIndexJobRecord.job_id == active.job_id,
                        SemanticIndexJobRecord.status.in_(_ACTIVE_STATUSES),
                    )
                    .values(
                        status=IndexingJobStatus.SUCCEEDED.value,
                        lease_owner=None,
                        lease_token=None,
                        lease_until=None,
                        updated_at=job.updated_at,
                    )
                )
            stored = job.model_copy(update={"generation": generation, "job_id": uuid4()}, deep=True)
            self.session.add(
                SemanticIndexJobRecord(
                    job_id=stored.job_id,
                    organization_id=stored.organization_id,
                    owner_id=stored.owner_id,
                    source_type=stored.source_type,
                    source_id=stored.source_id,
                    operation=stored.operation.value,
                    content_hash=stored.content_hash,
                    generation=generation,
                    status=stored.status.value,
                    attempts=stored.attempts,
                    max_attempts=stored.max_attempts,
                    next_attempt_at=stored.next_attempt_at,
                    created_at=stored.created_at,
                    updated_at=stored.updated_at,
                )
            )
            await self.session.flush()
            return stored

    async def claim(
        self,
        worker_id: str,
        now: datetime,
        lease_seconds: int = 300,
    ) -> IndexingJob | None:
        async with self._transaction():
            eligibility = []
            core = self.policy_settings
            if core is not None and core.deployment_profile != "legacy":
                from copilot_api.services.control import eligible_owners

                owners = await eligible_owners(self.session, core, "memory")
                # Deletions must still propagate to protect privacy.
                allowed = SemanticIndexJobRecord.operation == IndexingOperation.DELETE.value
                if owners is not None:
                    allowed = or_(allowed, SemanticIndexJobRecord.owner_id.in_(owners))
                eligibility.append(allowed)
            for _ in range(10):
                query = (
                    select(SemanticIndexJobRecord)
                    .where(*eligibility)
                    .where(
                        or_(
                            and_(
                                SemanticIndexJobRecord.status.in_(
                                    (IndexingJobStatus.QUEUED.value, IndexingJobStatus.RETRY.value)
                                ),
                                SemanticIndexJobRecord.next_attempt_at <= now,
                            ),
                            and_(
                                SemanticIndexJobRecord.status == IndexingJobStatus.LEASED.value,
                                SemanticIndexJobRecord.lease_until < now,
                            ),
                        )
                    )
                    .order_by(
                        SemanticIndexJobRecord.next_attempt_at,
                        SemanticIndexJobRecord.created_at,
                    )
                    .limit(1)
                    .with_for_update(skip_locked=True)
                )
                job = (await self.session.execute(query)).scalar_one_or_none()
                if job is None:
                    return None
                if job.attempts >= job.max_attempts:
                    job.status = IndexingJobStatus.FAILED.value
                    job.updated_at = now
                    continue
                job.attempts += 1
                job.status = IndexingJobStatus.LEASED.value
                job.lease_owner = worker_id
                job.lease_token = uuid4()
                job.lease_until = now + timedelta(seconds=lease_seconds)
                job.updated_at = now
                return IndexingJob.model_validate(job, from_attributes=True)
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
        async with self._transaction():
            result = await self.session.execute(
                update(SemanticIndexJobRecord)
                .where(
                    SemanticIndexJobRecord.job_id == job_id,
                    SemanticIndexJobRecord.lease_owner == worker_id,
                    SemanticIndexJobRecord.lease_token == lease_token,
                    SemanticIndexJobRecord.status == IndexingJobStatus.LEASED.value,
                    SemanticIndexJobRecord.lease_until >= now,
                    SemanticIndexJobRecord.generation == self._generation_query(),
                )
                .values(
                    lease_until=now + timedelta(seconds=lease_seconds),
                    updated_at=now,
                )
            )
            return result.rowcount == 1

    async def is_current(self, job: IndexingJob) -> bool:
        current = await self.get(job.job_id)
        if current is None:
            return False
        generation = await self._current_generation(job)
        return (
            current.lease_owner == job.lease_owner
            and current.lease_token == job.lease_token
            and current.generation == generation
        )

    async def is_deleted_since(self, job: IndexingJob) -> bool:
        latest = (
            await self.session.execute(
                select(SemanticIndexJobRecord)
                .where(
                    SemanticIndexJobRecord.organization_id == job.organization_id,
                    SemanticIndexJobRecord.owner_id == job.owner_id,
                    SemanticIndexJobRecord.source_type == job.source_type,
                    SemanticIndexJobRecord.source_id == job.source_id,
                    SemanticIndexJobRecord.generation > job.generation,
                )
                .order_by(SemanticIndexJobRecord.generation.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        return latest is not None and latest.operation == IndexingOperation.DELETE.value

    async def complete(
        self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID
    ) -> bool:
        return await self._finish(
            job_id, worker_id, IndexingJobStatus.SUCCEEDED, now, lease_token=lease_token
        )

    async def retry(
        self,
        job_id: UUID,
        worker_id: str,
        next_attempt_at: datetime,
        now: datetime,
        *,
        lease_token: UUID,
    ) -> bool:
        async with self._transaction():
            result = await self.session.execute(
                update(SemanticIndexJobRecord)
                .where(
                    SemanticIndexJobRecord.job_id == job_id,
                    SemanticIndexJobRecord.lease_owner == worker_id,
                    SemanticIndexJobRecord.lease_token == lease_token,
                    SemanticIndexJobRecord.status == IndexingJobStatus.LEASED.value,
                    SemanticIndexJobRecord.lease_until >= now,
                    SemanticIndexJobRecord.generation == self._generation_query(),
                )
                .values(
                    status=IndexingJobStatus.RETRY.value,
                    next_attempt_at=next_attempt_at,
                    lease_owner=None,
                    lease_token=None,
                    lease_until=None,
                    updated_at=now,
                )
            )
            return result.rowcount == 1

    async def fail(self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID) -> bool:
        return await self._finish(
            job_id, worker_id, IndexingJobStatus.FAILED, now, lease_token=lease_token
        )

    async def discard(
        self, job_id: UUID, worker_id: str, now: datetime, *, lease_token: UUID
    ) -> bool:
        async with self._transaction():
            result = await self.session.execute(
                update(SemanticIndexJobRecord)
                .where(
                    SemanticIndexJobRecord.job_id == job_id,
                    SemanticIndexJobRecord.lease_owner == worker_id,
                    SemanticIndexJobRecord.lease_token == lease_token,
                    SemanticIndexJobRecord.status == IndexingJobStatus.LEASED.value,
                    SemanticIndexJobRecord.generation != self._generation_query(),
                )
                .values(
                    status=IndexingJobStatus.SUCCEEDED.value,
                    lease_owner=None,
                    lease_token=None,
                    lease_until=None,
                    updated_at=now,
                )
            )
            return result.rowcount == 1

    async def get(self, job_id: UUID) -> IndexingJob | None:
        job = await self.session.get(SemanticIndexJobRecord, job_id)
        return IndexingJob.model_validate(job, from_attributes=True) if job is not None else None

    async def _active(self, job: IndexingJob) -> IndexingJob | None:
        current = (
            await self.session.execute(
                select(SemanticIndexJobRecord)
                .where(
                    SemanticIndexJobRecord.organization_id == job.organization_id,
                    SemanticIndexJobRecord.owner_id == job.owner_id,
                    SemanticIndexJobRecord.source_type == job.source_type,
                    SemanticIndexJobRecord.source_id == job.source_id,
                    SemanticIndexJobRecord.status.in_(_ACTIVE_STATUSES),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        return (
            IndexingJob.model_validate(current, from_attributes=True)
            if current is not None
            else None
        )

    async def _completed_current(self, job: IndexingJob) -> IndexingJob | None:
        current = (
            await self.session.execute(
                select(SemanticIndexJobRecord)
                .where(
                    SemanticIndexJobRecord.organization_id == job.organization_id,
                    SemanticIndexJobRecord.owner_id == job.owner_id,
                    SemanticIndexJobRecord.source_type == job.source_type,
                    SemanticIndexJobRecord.source_id == job.source_id,
                    SemanticIndexJobRecord.operation == job.operation.value,
                    SemanticIndexJobRecord.content_hash == job.content_hash,
                    SemanticIndexJobRecord.status == IndexingJobStatus.SUCCEEDED.value,
                    SemanticIndexJobRecord.generation == self._generation_query(),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        return (
            IndexingJob.model_validate(current, from_attributes=True)
            if current is not None
            else None
        )

    async def _next_generation(self, job: IndexingJob) -> int:
        statement = (
            insert(SemanticSourceGeneration)
            .values(
                organization_id=job.organization_id,
                owner_id=job.owner_id,
                source_type=job.source_type,
                source_id=job.source_id,
                generation=1,
                updated_at=job.updated_at,
            )
            .on_conflict_do_update(
                constraint="uq_semantic_source_generation_key",
                set_={
                    "generation": SemanticSourceGeneration.generation + 1,
                    "updated_at": job.updated_at,
                },
            )
            .returning(SemanticSourceGeneration.generation)
        )
        return (await self.session.execute(statement)).scalar_one()

    async def _current_generation(self, job: IndexingJob) -> int:
        return (
            await self.session.execute(
                select(SemanticSourceGeneration.generation).where(
                    SemanticSourceGeneration.organization_id == job.organization_id,
                    SemanticSourceGeneration.owner_id == job.owner_id,
                    SemanticSourceGeneration.source_type == job.source_type,
                    SemanticSourceGeneration.source_id == job.source_id,
                )
            )
        ).scalar_one()

    def _generation_query(self):
        return (
            select(SemanticSourceGeneration.generation)
            .where(
                SemanticSourceGeneration.organization_id == SemanticIndexJobRecord.organization_id,
                SemanticSourceGeneration.owner_id == SemanticIndexJobRecord.owner_id,
                SemanticSourceGeneration.source_type == SemanticIndexJobRecord.source_type,
                SemanticSourceGeneration.source_id == SemanticIndexJobRecord.source_id,
            )
            .scalar_subquery()
        )

    async def _finish(
        self,
        job_id: UUID,
        worker_id: str,
        status: IndexingJobStatus,
        now: datetime,
        *,
        lease_token: UUID,
    ) -> bool:
        async with self._transaction():
            result = await self.session.execute(
                update(SemanticIndexJobRecord)
                .where(
                    SemanticIndexJobRecord.job_id == job_id,
                    SemanticIndexJobRecord.lease_owner == worker_id,
                    SemanticIndexJobRecord.lease_token == lease_token,
                    SemanticIndexJobRecord.status == IndexingJobStatus.LEASED.value,
                    SemanticIndexJobRecord.lease_until >= now,
                    SemanticIndexJobRecord.generation == self._generation_query(),
                )
                .values(
                    status=status.value,
                    lease_owner=None,
                    lease_token=None,
                    lease_until=None,
                    updated_at=now,
                )
            )
            return result.rowcount == 1

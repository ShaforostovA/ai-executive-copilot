"""Integration points for RC6 semantic indexing (Kimi). RC8 never calls Qdrant.

Each hook runs inside the PostgreSQL transaction that changes indexable content, so RC6 can
insert its `semantic_index_jobs` outbox rows atomically with the change (contract:
docs/architecture/RC6_RC8_INDEXING_CONTRACT.md). The default implementation does nothing.

| hook                 | transaction                                   | RC6 action            |
|----------------------|-----------------------------------------------|-----------------------|
| `transcript_ready`   | worker `complete()` (status → READY)          | UPSERT all documents  |
| `transcript_changed` | segment edit, speaker rename                  | UPSERT transcript     |
| `minutes_changed`    | summary/item edit, confirm/reject, regenerate | UPSERT minutes/items  |
| `recording_deleted`  | hard delete (before the rows go)              | DELETE by recording   |

A full re-transcription calls `transcript_ready` again: segment UUIDs are new, so RC6 deletes
by `recording_id` and re-inserts (agreed in Issue #13).
"""

from typing import Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession


class SemanticIndexHooks(Protocol):
    async def transcript_ready(
        self, session: AsyncSession, organization_id: UUID, owner_id: UUID, recording_id: UUID
    ) -> None: ...

    async def transcript_changed(
        self, session: AsyncSession, organization_id: UUID, owner_id: UUID, recording_id: UUID
    ) -> None: ...

    async def minutes_changed(
        self, session: AsyncSession, organization_id: UUID, owner_id: UUID, recording_id: UUID
    ) -> None: ...

    async def recording_deleted(
        self, session: AsyncSession, organization_id: UUID, owner_id: UUID, recording_id: UUID
    ) -> None: ...


class NoopIndexHooks:
    async def transcript_ready(self, session, organization_id, owner_id, recording_id) -> None:  # noqa: ANN001
        return None

    async def transcript_changed(self, session, organization_id, owner_id, recording_id) -> None:  # noqa: ANN001
        return None

    async def minutes_changed(self, session, organization_id, owner_id, recording_id) -> None:  # noqa: ANN001
        return None

    async def recording_deleted(self, session, organization_id, owner_id, recording_id) -> None:  # noqa: ANN001
        return None


NOOP_HOOKS = NoopIndexHooks()

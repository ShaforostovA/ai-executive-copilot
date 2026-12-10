import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from copilot_api.schemas.auth import Principal

_T = TypeVar("_T")
_LOCK_RETRY_DELAY_SECONDS = 0.1


async def run_owner_integration_lock(
    session: AsyncSession,
    principal: Principal,
    provider: str,
    operation: Callable[[], Awaitable[_T]],
) -> _T:
    lock_key = f"{principal.organization_id}:{principal.user_id}:{provider}"
    while True:
        async with session.bind.begin() as lock_connection:
            acquired = (
                await lock_connection.execute(
                    text("SELECT pg_try_advisory_xact_lock(hashtext(:key))"),
                    {"key": lock_key},
                )
            ).scalar_one()
            if acquired:
                return await operation()
        await asyncio.sleep(_LOCK_RETRY_DELAY_SECONDS)

"""One-time promotion of an existing account from a private administrator console."""

import asyncio

from sqlalchemy import select

from copilot_api.core.config import Settings
from copilot_api.infrastructure.database.engine import (
    create_database_engine,
    create_session_factory,
)
from copilot_api.infrastructure.database.models import ControlEvent, Organization, User
from copilot_api.services.control import lock


async def main():
    slug = input("Organization slug: ").strip().lower()
    email = input("Existing user email: ").strip().lower()
    engine = create_database_engine(Settings())
    try:
        async with create_session_factory(engine)() as session, session.begin():
            await lock(session, write=True)
            if await session.scalar(select(User.id).where(User.access_role == "system")):
                raise SystemExit("System administrator already exists")
            user = await session.scalar(
                select(User)
                .join(Organization)
                .where(Organization.slug == slug, User.email == email, User.is_active)
            )
            if not user:
                raise SystemExit("Active account not found")
            user.access_role = "system"
            session.add(
                ControlEvent(
                    actor=user.id, organization_id=user.organization_id, action="bootstrap.system"
                )
            )
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

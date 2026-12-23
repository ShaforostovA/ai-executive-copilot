"""Only from linux-tests.sh on the private, disposable PostgreSQL test cluster."""

import asyncio
import os
import sys

from copilot_api.infrastructure.credentials import CredentialCipher
from copilot_api.infrastructure.database.models import (
    AIRequest,
    ControlEvent,
    Organization,
    SystemPolicy,
    User,
)
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine


async def main():
    source = make_url(os.environ["COPILOT_TEST_DATABASE_URL"])
    if (source.host, source.database, source.username) != (
        "pg",
        "disposable",
        "tester",
    ):
        raise SystemExit("Expected disposable integration cluster")
    mode = sys.argv[1]
    if mode not in ("seed", "verify"):
        raise SystemExit("Unknown test operation")
    engine = create_async_engine(
        source.set(database="restored") if mode == "verify" else source
    )
    cipher = CredentialCipher(SecretStr(os.environ["PROBE_KEY"]))
    marker = "probe-" + os.environ["PROBE_ID"]
    try:
        async with async_sessionmaker(engine)() as db, db.begin():
            policy = await db.get(SystemPolicy, 1)
            if mode == "seed":
                org = Organization(name="Restore probe", slug=marker)
                db.add(org)
                await db.flush()
                user = User(
                    organization_id=org.id,
                    email=marker + "@example.test",
                    password_hash="disabled",
                    is_active=False,
                    preferences={"step": 6},
                )
                db.add(user)
                await db.flush()
                db.add(AIRequest(owner_id=user.id, organization_id=org.id))
                db.add(
                    ControlEvent(
                        actor=user.id, organization_id=org.id, action="restore.test"
                    )
                )
                policy.config = {
                    "keys": {
                        "speechkit": cipher.encrypt_credentials("speechkit", marker)
                    }
                }
            else:
                user = (
                    await db.scalars(
                        select(User).where(User.email == marker + "@example.test")
                    )
                ).one()
                assert not user.is_active and user.preferences["step"] == 6
                assert await db.scalar(
                    select(AIRequest.id).where(AIRequest.owner_id == user.id)
                )
                assert await db.scalar(
                    select(ControlEvent.id).where(
                        ControlEvent.actor == user.id,
                        ControlEvent.action == "restore.test",
                    )
                )
                assert cipher.decrypt_credentials(
                    policy.config["keys"]["speechkit"]
                ) == ("speechkit", marker)
                print("RESTORED_CREDENTIAL_BUDGET_AND_POLICY_OK")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

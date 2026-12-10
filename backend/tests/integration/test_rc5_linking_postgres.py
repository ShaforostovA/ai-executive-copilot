# ruff: noqa: F811  (pytest fixtures imported from rc5_support)
"""RC5 account linking on PostgreSQL: one-time tokens, confirmation, isolation, API."""

import asyncio
import logging
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from rc5_support import create_owner, database_url, rc5_migrated, session_factory  # noqa: F401
from sqlalchemy import func, select

from copilot_api.core.config import Settings
from copilot_api.main import create_app
from copilot_api.notifications.categories import DeliveryStatus
from copilot_api.services.dependencies import get_current_principal
from copilot_api.telegram.linking import (
    NoPendingLinkError,
    StartOutcome,
    TelegramLinkService,
    hash_link_token,
)
from copilot_api.telegram.models import (
    NotificationOutbox,
    NotificationState,
    TelegramLink,
    TelegramLinkToken,
)
from copilot_api.telegram.settings import TelegramSettings

pytestmark = pytest.mark.asyncio
TG_USER = 700000001


async def start(factory, token: str, user: int = TG_USER, **kwargs) -> StartOutcome:
    async with factory() as session:
        return await TelegramLinkService(session).consume_start(
            token,
            telegram_user_id=user,
            chat_id=kwargs.pop("chat_id", user),
            chat_type=kwargs.pop("chat_type", "private"),
            username=kwargs.pop("username", "synthetic_user"),
            **kwargs,
        )


async def issue(factory, principal, now: datetime | None = None) -> str:
    async with factory() as session:
        issued = await TelegramLinkService(session).issue_token(
            principal.organization_id, principal.user_id, now
        )
    return issued.token


async def test_token_is_stored_hashed_and_reissue_invalidates_previous(session_factory) -> None:
    owner = await create_owner(session_factory)
    first = await issue(session_factory, owner)
    second = await issue(session_factory, owner)
    async with session_factory() as session:
        rows = (await session.execute(select(TelegramLinkToken))).scalars().all()
    assert {row.token_hash for row in rows} == {hash_link_token(first), hash_link_token(second)}
    assert all(first not in row.token_hash and second not in row.token_hash for row in rows)
    assert await start(session_factory, first) is StartOutcome.INVALID_TOKEN
    assert await start(session_factory, second) is StartOutcome.PENDING_CREATED


async def test_token_is_single_use_expires_and_requires_private_chat(session_factory) -> None:
    owner = await create_owner(session_factory)
    token = await issue(session_factory, owner)
    assert await start(session_factory, token, chat_type="group", chat_id=-100) is (
        StartOutcome.NOT_PRIVATE_CHAT
    )
    assert await start(session_factory, token) is StartOutcome.PENDING_CREATED
    assert await start(session_factory, token, user=TG_USER + 1) is StartOutcome.INVALID_TOKEN

    expired = await issue(session_factory, owner, datetime.now(UTC) - timedelta(minutes=11))
    assert await start(session_factory, expired) is StartOutcome.INVALID_TOKEN
    assert await start(session_factory, "not a token") is StartOutcome.INVALID_TOKEN


async def test_concurrent_start_with_same_token_links_once(session_factory) -> None:
    owner = await create_owner(session_factory)
    token = await issue(session_factory, owner)
    outcomes = await asyncio.gather(
        *(start(session_factory, token, user=TG_USER + index) for index in range(5))
    )
    assert outcomes.count(StartOutcome.PENDING_CREATED) == 1
    async with session_factory() as session:
        pending = (
            await session.execute(select(func.count()).select_from(TelegramLink))
        ).scalar_one()
    assert pending == 1


async def test_confirmation_activates_and_starts_watermark_now(session_factory) -> None:
    owner = await create_owner(session_factory)
    await start(session_factory, await issue(session_factory, owner))
    async with session_factory() as session:
        service = TelegramLinkService(session)
        snapshot = await service.snapshot(owner.organization_id, owner.user_id)
        assert snapshot.pending is not None and snapshot.active is None
        link = await service.confirm(owner.organization_id, owner.user_id)
        assert link.status == "ACTIVE"
        assert (await service.active_link_for_telegram_user(TG_USER)).owner_id == owner.user_id
        state = await session.get(NotificationState, (owner.organization_id, owner.user_id))
    assert state is not None
    assert abs((state.analysis_watermark_at - datetime.now(UTC)).total_seconds()) < 60


async def test_confirmation_is_owner_scoped_and_expires(session_factory) -> None:
    owner = await create_owner(session_factory)
    other = await create_owner(session_factory, email="other@example.test")
    await start(session_factory, await issue(session_factory, owner))
    async with session_factory() as session:
        with pytest.raises(NoPendingLinkError):
            await TelegramLinkService(session).confirm(other.organization_id, other.user_id)
        with pytest.raises(NoPendingLinkError):
            await TelegramLinkService(session).confirm(
                owner.organization_id, owner.user_id, datetime.now(UTC) + timedelta(minutes=11)
            )
        assert (
            await TelegramLinkService(session).snapshot(owner.organization_id, owner.user_id)
        ).pending is None


async def test_relinking_telegram_user_to_another_account_revokes_previous(session_factory) -> None:
    first = await create_owner(session_factory, email="first@example.test")
    second = await create_owner(session_factory, email="second@example.test")
    await start(session_factory, await issue(session_factory, first))
    async with session_factory() as session:
        await TelegramLinkService(session).confirm(first.organization_id, first.user_id)
        session.add(
            NotificationOutbox(
                organization_id=first.organization_id,
                owner_id=first.user_id,
                category="TEST",
                dedup_key="test:pending",
                status=DeliveryStatus.PENDING.value,
                payload={},
                next_attempt_at=datetime.now(UTC),
            )
        )
        await session.commit()
    await start(session_factory, await issue(session_factory, second))
    async with session_factory() as session:
        await TelegramLinkService(session).confirm(second.organization_id, second.user_id)
        statuses = {
            (link.owner_id, link.status)
            for link in (await session.execute(select(TelegramLink))).scalars()
        }
        outbox = (await session.execute(select(NotificationOutbox))).scalar_one()
    assert (first.user_id, "REVOKED") in statuses
    assert (second.user_id, "ACTIVE") in statuses
    assert outbox.status == "CANCELLED"


async def test_reject_and_unlink(session_factory) -> None:
    owner = await create_owner(session_factory)
    await start(session_factory, await issue(session_factory, owner))
    async with session_factory() as session:
        service = TelegramLinkService(session)
        await service.reject(owner.organization_id, owner.user_id)
        assert (await service.snapshot(owner.organization_id, owner.user_id)).pending is None
    await start(session_factory, await issue(session_factory, owner))
    unused = await issue(session_factory, owner)
    # A newer request supersedes the previous pending one; only one stays open.
    assert await start(session_factory, unused) is StartOutcome.PENDING_CREATED
    async with session_factory() as session:
        open_links = (
            await session.execute(
                select(func.count())
                .select_from(TelegramLink)
                .where(TelegramLink.status == "PENDING")
            )
        ).scalar_one()
    assert open_links == 1
    async with session_factory() as session:
        service = TelegramLinkService(session)
        await service.confirm(owner.organization_id, owner.user_id)
        assert await service.unlink(owner.organization_id, owner.user_id) is True
        assert await service.unlink(owner.organization_id, owner.user_id) is False
        assert await service.active_link_for_telegram_user(TG_USER) is None


def make_client(factory_url: str, principal, telegram: TelegramSettings, environment="test"):
    settings = Settings(
        _env_file=None,
        environment=environment,
        database_url=factory_url,
        session_cookie_secure=environment == "production",
    )
    app = create_app(settings)
    app.state.telegram_settings = telegram
    app.dependency_overrides[get_current_principal] = lambda: principal
    return TestClient(app, headers={"Origin": "http://testserver"})


async def test_api_flow_with_mock_transport(session_factory, rc5_migrated, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    owner = await create_owner(session_factory)
    telegram = TelegramSettings(_env_file=None, transport="mock", bot_username="copilot_demo_bot")
    with make_client(rc5_migrated, owner, telegram) as client:
        assert client.get("/api/v1/telegram/link").json()["status"] == "NOT_LINKED"
        created = client.post("/api/v1/telegram/link-token")
        assert created.status_code == 201
        token = created.json()["token"]
        assert created.json()["deep_link"] == f"https://t.me/copilot_demo_bot?start={token}"
        assert created.json()["command"] == f"/start {token}"

        reply = client.post(
            "/api/v1/telegram/mock/start",
            json={"token": token, "telegram_user_id": 100000001, "username": "demo_user"},
        )
        assert reply.status_code == 200
        assert "подтвердите" in reply.json()["reply"]
        status = client.get("/api/v1/telegram/link").json()
        assert status["status"] == "PENDING"
        assert status["telegram_username"] == "demo_user"
        assert status["telegram_user_hint"] == "•••0001"
        assert "100000001" not in str(status)

        assert (
            client.post(
                "/api/v1/telegram/mock/start",
                json={
                    "token": token,
                    "telegram_user_id": 100000002,
                },
            )
            .json()["reply"]
            .startswith("Код подключения недействителен")
        )

        confirmed = client.post("/api/v1/telegram/link/confirm")
        assert confirmed.status_code == 200 and confirmed.json()["status"] == "ACTIVE"
        assert client.post("/api/v1/telegram/link/confirm").status_code == 409
        assert client.get("/api/v1/telegram/mock/messages").json() == []

        assert client.delete("/api/v1/telegram/link").status_code == 204
        assert client.get("/api/v1/telegram/link").json()["status"] == "NOT_LINKED"
        assert (
            client.post(
                "/api/v1/telegram/link-token", headers={"Origin": "https://evil.test"}
            ).status_code
            == 403
        )
    assert token not in caplog.text


async def test_api_disabled_rate_limited_and_mock_hidden_in_production(
    session_factory, rc5_migrated
) -> None:
    owner = await create_owner(session_factory)
    with make_client(rc5_migrated, owner, TelegramSettings(_env_file=None)) as client:
        assert client.get("/api/v1/telegram/link").json()["transport"] == "disabled"
        assert client.post("/api/v1/telegram/link-token").status_code == 503
        assert (
            client.post(
                "/api/v1/telegram/mock/start", json={"token": "x" * 43, "telegram_user_id": 1}
            ).status_code
            == 404
        )

    limited = TelegramSettings(_env_file=None, transport="mock", link_token_rate_limit_per_minute=2)
    with make_client(rc5_migrated, owner, limited) as client:
        codes = [client.post("/api/v1/telegram/link-token").status_code for _ in range(3)]
        assert codes == [201, 201, 429]

    live = TelegramSettings(
        _env_file=None, transport="live", bot_token="1:synthetic", bot_username="copilot_bot"
    )
    with make_client(rc5_migrated, owner, live) as client:
        assert client.get("/api/v1/telegram/mock/messages").status_code == 404
        body = client.get("/api/v1/telegram/link").text
        assert "1:synthetic" not in body

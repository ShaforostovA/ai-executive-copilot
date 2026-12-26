import pytest
from cryptography.fernet import Fernet
from fastapi import HTTPException
from fastapi.testclient import TestClient
from rc8_support import PASSWORD, create_owner, database_url, factory, rc8_migrated  # noqa:F401

from copilot_api.core.config import Settings
from copilot_api.infrastructure.database.models import SystemPolicy, User
from copilot_api.main import create_app
from copilot_api.services.control import lock


@pytest.mark.asyncio
async def test_control(factory, database_url, monkeypatch):  # noqa:F811
    a, _ = await create_owner(factory)
    b, _ = await create_owner(factory)
    async with factory() as db:
        (await db.get(User, a.user_id)).access_role = "system"
        (await db.get(SystemPolicy, 1)).config = {}
        await db.commit()
    s = Settings(
        _env_file=None,
        environment="test",
        database_url=database_url,
        session_cookie_secure=False,
        deployment_profile="lite",
        credential_encryption_key=Fernet.generate_key().decode(),
    )
    url = "/api/v1/settings"

    def login(c, u):
        assert (
            c.post(
                "/api/v1/auth/login",
                json=dict(organization_slug=u.organization_slug, email=u.email, password=PASSWORD),
            ).status_code
            == 200
        )

    with TestClient(create_app(s), headers={"Origin": "http://testserver"}) as c:
        assert c.get(url).status_code == 401
        login(c, b)
        assert c.get(url + "/resources").status_code == 403
        assert c.get(url).json()["members"] == []
        enable = dict(action="toggle", key="mail", enabled=True)
        assert c.put(url, json=enable).status_code == 403
        assert c.post("/api/v1/integrations/yandex/sync").status_code == 403
        profile = dict(
            action="profile",
            value="Europe/Paris",
            start=8,
            start_minute=30,
            end=17,
            end_minute=45,
            weekdays=[0, 2, 5],
        )
        assert c.put(url, json={**profile, "step": 2}).status_code == 403
        assert c.put(url, json=profile).is_success
        assert c.get(url).json()["preferences"]["start_minute"] == 30
        for bad in (
            {"value": "Mars/Foo"},
            {"start_minute": 60},
            {"end": 8, "end_minute": 30},
            {"weekdays": []},
            {"weekdays": [0, 0]},
            {"weekdays": [7]},
        ):
            assert c.put(url, json={**profile, **bad}).status_code == 422
        assert c.get(url).json()["preferences"]["weekdays"] == [0, 2, 5]
        login(c, a)
        assert not c.get(url).json()["preferences"].get("weekdays")
        assert c.put(url, json={**profile, "step": 2}).is_success
        assert c.get(url).json()["preferences"]["step"] == 2
        assert c.get(url + "/resources").json()["postgres"] == "ok"
        assert c.put(url, json=dict(action="access", target=str(b.user_id))).status_code == 403
        assert c.put(url, json=dict(action="wizard", step=4)).is_success
        assert c.put(url, json=enable).is_success
        async with factory() as tx:
            await lock(tx, slot=True)
            assert c.put(url, json=enable).status_code == 409
            async with factory() as second:
                with pytest.raises(HTTPException):
                    await lock(second, slot=True)
        assert c.put(url, json=dict(action="toggle", key="local", enabled=True)).status_code == 409
        assert c.put(
            url, json=dict(action="provider", key="text", value="gigachat", confirmed=True)
        ).is_success
        assert c.put(
            url, json=dict(action="create", value="new@example.test", password=PASSWORD)
        ).is_success
        assert c.put(
            url,
            json=dict(
                action="credential",
                key="speechkit",
                password=PASSWORD,
                enabled=True,
                confirmed=True,
            ),
        ).is_success
        from unittest.mock import AsyncMock, MagicMock

        from copilot_api.infrastructure.gigachat import provider

        mock = MagicMock()
        call = AsyncMock(return_value='{"ok":true}')
        mock.return_value.__aenter__.return_value.structured_reply = call
        monkeypatch.setattr(provider, "GigaChatProvider", mock)
        probe = dict(action="probe", key="gigachat", confirmed=True)
        assert c.put(url, json=probe).status_code == 403
        assert c.put(
            url, json=dict(action="toggle", key="external", enabled=True, confirmed=True)
        ).is_success
        assert c.put(url, json=probe).status_code == 403
        assert c.put(url, json=dict(action="consent", enabled=True, confirmed=True)).is_success
        assert c.put(url, json=probe).status_code == 409
        c.app.state.settings = s.model_copy(
            update={"gigachat_enabled": True, "gigachat_credentials": "dummy-only"}
        )
        assert c.put(url, json={**probe, "confirmed": False}).status_code == 403
        call.assert_not_awaited()
        assert c.put(url, json=probe).is_success
        assert c.put(url, json=probe).status_code == 429
        call.assert_awaited_once()
        c.app.state.settings = s
        assert PASSWORD not in c.get(url).text
        async with factory() as conn:
            assert PASSWORD not in str((await conn.get(SystemPolicy, 1)).config)
        assert c.put(url, json=dict(action="pause", key="mail", enabled=True)).is_success
        assert c.post("/api/v1/integrations/yandex/sync").status_code == 403
    with TestClient(create_app(s), headers={"Origin": "http://testserver"}) as c:
        login(c, a)
        data = c.get(url).json()
        assert data["preferences"]["step"] == 4 and data["providers"]["text"] == "gigachat"
        assert data["modules"][0]["paused"] and data["modules"][0]["enabled"]
        assert len(data["members"]) == 2 and all(
            u["email"] != "other@example.test" for u in data["members"]
        )


@pytest.mark.asyncio
async def test_existing_database_upgrade(factory, database_url):  # noqa:F811
    from rc8_support import alembic
    from sqlalchemy import text

    owner, _ = await create_owner(factory)
    async with factory() as db:
        before = (await db.get(User, owner.user_id)).password_hash
    alembic(database_url, "downgrade", "v1_20261217_0003")
    try:
        async with factory() as db:
            assert (
                await db.scalar(text("select email from users where id=:id"), {"id": owner.user_id})
                == owner.email
            )
    finally:
        alembic(database_url, "upgrade", "head")
    async with factory() as db:
        after = await db.get(User, owner.user_id)
        assert after.password_hash == before
        assert after.access_role == "user" and after.preferences == {}
        assert (await db.get(SystemPolicy, 1)).config == {}


@pytest.mark.asyncio
async def test_read_only_yandex_policy(factory, database_url, monkeypatch):  # noqa: F811
    import test_postgresql_auth as auth

    from copilot_api.infrastructure.yandex_imap import YandexIMAPAuthenticationError
    from copilot_api.routers import calendar, yandex
    from copilot_api.services import dependencies

    class Mail(auth.MockIMAPClient):
        fail = True

        async def verify_credentials(self, *args, **kwargs):
            if self.fail:
                raise YandexIMAPAuthenticationError("untrusted-private-response")

        async def fetch_new(
            self, username, password, folder, uid_validity, last_uid, limit, since=None
        ):
            return await super().fetch_new(
                username, password, folder, uid_validity, last_uid, limit
            )

    owner, _ = await create_owner(factory)
    async with factory() as db:
        (await db.get(User, owner.user_id)).access_role = "system"
        (await db.get(SystemPolicy, 1)).config = {}
        await db.commit()
    s = Settings(
        _env_file=None,
        environment="test",
        database_url=database_url,
        session_cookie_secure=False,
        deployment_profile="lite",
        credential_encryption_key=Fernet.generate_key().decode(),
        yandex_imap_host="127.0.0.1",
        calendar_caldav_base_url="https://127.0.0.1",
    )
    mail = Mail()
    cal = auth.MockCalendarProvider()
    monkeypatch.setattr(yandex, "YandexIMAPClient", lambda *a: mail)
    monkeypatch.setattr(calendar, "YandexCalDAVClient", lambda *a: cal)
    monkeypatch.setattr(
        dependencies, "GigaChatProvider", lambda *a: pytest.fail("Unexpected AI call")
    )
    url = "/api/v1/settings"
    imap = "/api/v1/integrations/yandex"
    dav = "/api/v1/integrations/calendar/yandex"
    credentials = {"email": owner.email, "password": "private-fixture-only"}
    with TestClient(create_app(s), headers={"Origin": "http://testserver"}) as c:
        assert c.post(
            "/api/v1/auth/login",
            json=dict(
                organization_slug=owner.organization_slug, email=owner.email, password=PASSWORD
            ),
        ).is_success
        assert (
            c.post(
                imap + "/connect", json=credentials, headers={"Origin": "https://invalid.test"}
            ).json()["error"]["code"]
            == "csrf_rejected"
        )
        assert (
            c.post(imap + "/connect", json=credentials).json()["error"]["code"] == "module_disabled"
        )

        def enable(key):
            return c.put(url, json=dict(action="toggle", key=key, enabled=True, confirmed=True))

        assert enable("mail").status_code == 409
        assert "EnableYandexRead" in c.get(url).text
        c.app.state.settings = s.model_copy(
            update={
                "yandex_relay": True,
                "yandex_imap_host": "imap.yandex.com",
                "calendar_caldav_base_url": "https://caldav.yandex.ru",
                "yandex_auto_sync_enabled": True,
            }
        )
        assert enable("mail").is_success
        assert c.post(imap + "/connect", json=credentials).is_success
        assert c.post(imap + "/verify").status_code == 502
        mail.fail = False
        assert c.post(imap + "/verify").is_success
        response = c.post(imap + "/sync")
        assert response.is_success and response.json()["imported_messages"] == 2
        assert response.json()["analyzed_messages"] == 0
        assert enable("mail_auto").is_success
        assert not c.get(imap + "/scheduler").json()["active"]
        opt = dict(action="pause", key="mail_auto", enabled=False)
        assert c.put(url, json=opt).status_code == 409
        assert c.put(url, json={**opt, "confirmed": True}).is_success
        assert c.get(imap + "/scheduler").json()["active"]
        assert c.post(dav + "/connect", json=credentials).status_code == 403
        assert enable("calendar").is_success
        assert c.post(dav + "/connect", json=credentials).is_success
        assert c.post(dav + "/verify").is_success
        assert c.put(dav + "/selection", json={"calendar_ids": ["mock-work"]}).is_success
        result = c.post(dav + "/sync")
        assert result.is_success and result.json()["analyzed_events"] == 0
        assert not c.app.state.settings.calendar_write_enabled
        result = c.get(url)
        assert set(result.json()["connected"]) == {"yandex_email", "yandex_calendar"}
        assert "result.verify.mail.502" in result.text
        assert (
            "private-fixture-only" not in result.text
            and "untrusted-private-response" not in result.text
        )
        assert c.put(url, json=dict(action="toggle", key="mail", enabled=False)).is_success
        assert c.post(imap + "/sync").status_code == 403
        assert c.get(dav + "/calendars").is_success
        assert c.delete(imap).is_success

"""A single synthetic owner journey with real PostgreSQL and no provider network."""

import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import httpx
import pytest
import test_postgresql_auth as auth
import test_rc5_bot_postgres as telegram
import test_rc8_api_postgres as meetings
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
from pydantic import SecretStr
from rc8_support import create_owner, database_url, factory, rc8_migrated, write_wav  # noqa: F401

from copilot_api.core.config import Settings
from copilot_api.infrastructure.calendar.yandex_caldav import YandexCalDAVClient
from copilot_api.infrastructure.credentials import CredentialCipher
from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
from copilot_api.main import create_app
from copilot_api.notifications.digest import DigestService
from copilot_api.notifications.settings_service import NotificationSettingsService
from copilot_api.routers import calendar
from copilot_api.schemas.common import DataOrigin
from copilot_api.telegram.intake import MessageIntake


class Analysis(auth.MockAnalysisProvider):
    synthetic_only = True

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        pass

    async def analyze(self, source):
        item = await super().analyze(source)
        return item.model_copy(update={"summary": source.content, "data_origin": DataOrigin.DEMO})


@pytest.mark.asyncio
async def test_daily_journey(factory, database_url, tmp_path, monkeypatch):  # noqa: F811
    owner, _ = await create_owner(factory)
    other, _ = await create_owner(factory, "second@example.test")
    key = Fernet.generate_key().decode()
    marker = "проект" + uuid4().hex[:8]
    task = f"Мария подготовит медиаплан {marker}"
    now = datetime.now(UTC)
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=database_url,
        credential_encryption_key=SecretStr(key),
        session_cookie_secure=False,
        semantic_enabled=True,
        semantic_use_mock_providers=True,
        assistant_enabled=True,
        assistant_use_mock_provider=True,
        calendar_write_enabled=True,
    )
    speech = meetings.transcription_settings(tmp_path)
    cipher = CredentialCipher(SecretStr(key))
    inbox = auth.StaticMailboxClient([1])
    inbox.data_origin = DataOrigin.DEMO
    inbox.messages[0] = inbox.messages[0].model_copy(
        update={"subject": task, "content": task, "timestamp": now}
    )
    async with factory() as session:
        repo = PostgresDashboardRepository(session)
        mail = auth.YandexMailService(session, repo, inbox, cipher, {"INBOX"})
        await mail.connect(owner, owner.email, "synthetic-only", "INBOX")
        workflow = auth.AnalysisWorkflowService(
            repo, Analysis(), "mock", per_minute_limit=10, daily_limit=20
        )
        assert (await mail.sync(owner, workflow)).imported_messages == 1
        assert (await mail.sync(owner, workflow)).imported_messages == 0
        bot, transport = await telegram.linked_bot(factory, owner)
        bot.intake = MessageIntake(
            settings.model_copy(update={"gigachat_enabled": True}),
            transport,
            "mock",
            provider_factory=lambda _: Analysis(),
        )
        for i, value in [(1, "/import_on"), (2, task), (2, task), (3, "/import_off"), (4, task)]:
            update = telegram.message(value, update_id=i)
            update["message"]["date"] = int(now.timestamp())
            await bot.handle_update(update)
        items = (
            await repo.get_current_digest(owner.organization_id, owner.user_id)
        ).attention_items
        assert len(items) == 2 and all(marker in item.summary for item in items)
        assert {item.source_type for item in items} == {"telegram", "yandex_email"}
        prefs = await NotificationSettingsService(session).get(owner.organization_id, owner.user_id)
        digest = await DigestService(session).build(
            owner.organization_id, owner.user_id, prefs, "morning"
        )
        assert {entry.source_id for entry in digest.top} == {item.source_id for item in items}
        cal = auth.calendar_service(session, auth.MockCalendarProvider(), key)
        await cal.connect(owner, owner.email, "synthetic-only")
        await cal.verify(owner)
        await cal.select_calendars(owner, ["mock-work"])
        await cal.sync(owner)

    writes = []

    def handler(request):
        if request.method == "PROPFIND":
            return httpx.Response(
                207,
                text='<multistatus xmlns="DAV:"><current-user-privilege-set><privilege><bind/></privilege></current-user-privilege-set></multistatus>',
            )
        if request.method == "REPORT":
            if writes:
                body = (
                    '<multistatus xmlns="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
                    "<response><href>/calendars/work/daily.ics</href><propstat><prop>"
                    "<getetag>v1</getetag><c:calendar-data><![CDATA["
                    + writes[0].decode()
                    + "]]></c:calendar-data></prop><status>HTTP/1.1 200 OK</status>"
                    "</propstat></response><sync-token>v1</sync-token></multistatus>"
                )
                return httpx.Response(207, text=body)
            return httpx.Response(207, text='<multistatus xmlns="DAV:"/>')
        if request.method == "GET":
            return httpx.Response(200, content=writes[0]) if writes else httpx.Response(404)
        assert request.method == "PUT"
        writes.append(request.content)
        return httpx.Response(201)

    def service(request, session):
        provider = YandexCalDAVClient(
            base_url="https://caldav.mock",
            client=httpx.AsyncClient(transport=httpx.MockTransport(handler)),
        )
        return auth.CalendarService(session, provider, cipher, settings)

    monkeypatch.setattr(calendar, "_service", service)

    def restart():
        app = create_app(settings)
        app.state.transcription_settings = speech
        return TestClient(app, headers=meetings.ORIGIN)

    index = "/api/v1/semantic/index"
    search = "/api/v1/semantic/search"
    planner = "/api/v1/calendar/planner/"
    with restart() as client:
        meetings.login(client, owner)
        assert client.post(index, json={}).status_code == 200
        hits = client.post(
            search, json={"query": task, "source_types": ["telegram", "yandex_email"]}
        ).json()["results"]
        assert {hit["source_id"] for hit in hits} == {str(item.source_id) for item in items}
        first = (now + timedelta(days=5)).date()
        body = {
            "first": str(first),
            "last": str(first + timedelta(days=6)),
            "zone": "Europe/Moscow",
            "title": marker,
            "duration": 30,
        }
        options = client.post(planner + "options", json=body).json()["options"]
        choice = {**body, "start": options[0], "calendar_id": "mock-work"}
        version = client.post(planner + "preview", json=choice).json()["version"]
        assert (
            client.post(
                planner + "confirm", json={"version": version, "confirmed": False}
            ).status_code
            == 422
        )
        assert not writes
        for _ in range(2):
            assert (
                client.post(
                    planner + "confirm", json={"version": version, "confirmed": True}
                ).status_code
                == 200
            )
        assert len(writes) == 1
        async with factory() as session:
            sync = service(None, session)
            try:
                assert (await sync.sync(owner)).imported_events == 1
                assert (await sync.sync(owner)).imported_events == 0
            finally:
                await sync.client.aclose()
        audio = write_wav(tmp_path / "plan.wav", 60, rate=8000).read_bytes()
        created = client.post(
            meetings.BASE + "/recordings", json=meetings.create_payload(len(audio), title=marker)
        ).json()
        path = meetings.BASE + "/recordings/" + created["recording"]["recording_id"]
        assert (
            client.put(
                created["upload_url"],
                content=audio,
                headers={"Content-Type": "application/octet-stream"},
            ).status_code
            == 202
        )
    assert await meetings.run_worker(factory, speech) is meetings.JobOutcome.READY
    with restart() as client:
        meetings.login(client, owner)
        item = client.get(path + "/minutes").json()["action_items"][0]
        due = str(first + timedelta(days=8))
        assert (
            client.put(
                path + "/minutes/items/" + item["item_id"], json={"due_date": due}
            ).status_code
            == 200
        )
    with restart() as client:
        meetings.login(client, owner)
        saved = client.get(path + "/minutes").json()["action_items"][0]
        assert saved["due_date"] == due
        assert client.post(index, json={}).status_code == 200
        segment = next(
            s
            for s in client.get(path + "/transcript").json()["segments"]
            if s["segment_id"] == saved["sources"][0]["segment_id"]
        )
        answer = client.post(
            "/api/v1/assistant/chat",
            json={"question": segment["text"], "source_types": ["transcript_segment"]},
        ).json()
        assert any(c["segment_id"] == segment["segment_id"] for c in answer["citations"])
        meetings.login(client, other)
        assert client.get(path).status_code == 404
        assert not client.post(search, json={"query": task}).json()["results"]
    async with factory() as session:
        mail = auth.YandexMailService(
            session, PostgresDashboardRepository(session), inbox, cipher, {"INBOX"}
        )
        await mail.revoke(owner)
        count = inbox.calls
        with pytest.raises(auth.YandexIntegrationError):
            await mail.sync(owner, None)
        assert inbox.calls == count


@pytest.mark.asyncio
async def test_live_and_demo_cookie_names_isolate_sessions(factory, database_url):  # noqa: F811
    """Use one disposable DB so even a valid session must be ignored under the other name."""
    a, _ = await create_owner(factory)
    b, _ = await create_owner(factory, "second@example.test")

    def client(name):
        settings = Settings(
            _env_file=None,
            environment="test",
            database_url=database_url,
            session_cookie_name=name,
            allowed_origins="https://testserver",
            session_cookie_secure=True,
        )
        return TestClient(
            create_app(settings),
            base_url="https://testserver",
            headers={"Origin": "https://testserver"},
        )

    me = "/api/v1/auth/me"
    with client("copilot_live") as live, client("copilot_session") as demo:
        meetings.login(live, a)
        demo.cookies.update(live.cookies)
        assert demo.get(me).status_code == 401
        meetings.login(demo, b)
        live.cookies.update(demo.cookies)
        assert live.get(me).json()["user_id"] == str(a.user_id)
        assert demo.get(me).json()["user_id"] == str(b.user_id)
        assert live.post("/api/v1/auth/logout").status_code == 204
        assert live.get(me).status_code == 401
        assert demo.get(me).json()["user_id"] == str(b.user_id)


@pytest.mark.asyncio
async def test_admin_reset_invalidates_only_target_sessions(factory, database_url):  # noqa: F811
    from rc8_support import PASSWORD

    from copilot_api.services.auth import AuthService

    owner, _ = await create_owner(factory)
    other, _ = await create_owner(factory, "second@example.test")
    async with factory() as session:
        auth_service = AuthService(session, 30)
        first = await auth_service.login(owner.organization_slug, owner.email, PASSWORD)
        second = await auth_service.login(owner.organization_slug, owner.email, PASSWORD)
        independent = await auth_service.login(other.organization_slug, other.email, PASSWORD)
    new_password = uuid4().hex
    subprocess.run(
        [sys.executable, str(Path(__file__).parents[2] / "scripts/create_initial_user.py")],
        env=dict(
            os.environ,
            COPILOT_DATABASE_URL=database_url,
            COPILOT_ADMIN_ORGANIZATION_SLUG=owner.organization_slug,
            COPILOT_ADMIN_ORGANIZATION_NAME="Synthetic",
            COPILOT_ADMIN_EMAIL=owner.email,
            COPILOT_ADMIN_PASSWORD=new_password,
        ),
        check=True,
        capture_output=True,
    )
    async with factory() as session:
        auth_service = AuthService(session, 30)
        assert await auth_service.get_principal(first.token) is None
        assert await auth_service.get_principal(second.token) is None
        assert await auth_service.get_principal(independent.token) == other
        assert await auth_service.login(owner.organization_slug, owner.email, PASSWORD) is None
        assert await auth_service.login(owner.organization_slug, owner.email, new_password)

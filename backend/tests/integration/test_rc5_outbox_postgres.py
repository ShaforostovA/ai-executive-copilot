# ruff: noqa: F811  (pytest fixtures imported from rc5_support)
"""RC5 notification outbox, worker and API on PostgreSQL with the mock Telegram transport.

End-to-end: synthetic email → AI analysis via mock provider → PostgreSQL → outbox → mock
Telegram transport → delivery confirmation.
"""

import asyncio
import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from rc5_support import (  # noqa: F401
    add_analysis,
    add_connection,
    calendar_unavailable,
    create_owner,
    database_url,
    rc5_migrated,
    session_factory,
)
from sqlalchemy import func, select, update

from copilot_api.core.config import Settings
from copilot_api.infrastructure.database.models import AnalysisResult
from copilot_api.infrastructure.database.repository import PostgresDashboardRepository
from copilot_api.main import create_app
from copilot_api.notifications.categories import DeliveryStatus, NotificationCategory
from copilot_api.notifications.outbox import claim_batch, enqueue
from copilot_api.notifications.settings_service import (
    NotificationSettingsService,
    NotificationSettingsUpdate,
)
from copilot_api.notifications.worker import (
    NotificationDispatcher,
    NotificationWorker,
    TelegramRateLimiter,
)
from copilot_api.schemas.common import DataOrigin
from copilot_api.schemas.dashboard import AttentionItem, SourceDetail
from copilot_api.services.dependencies import get_current_principal
from copilot_api.services.workflow import AnalysisWorkflowService
from copilot_api.telegram.linking import TelegramLinkService
from copilot_api.telegram.models import NotificationOutbox, TelegramLink
from copilot_api.telegram.settings import TelegramSettings
from copilot_api.telegram.transport import (
    HttpTelegramTransport,
    MockTelegramTransport,
    TelegramBadRequest,
    TelegramForbidden,
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramServerError,
)
from copilot_api.transcription.models import MeetingRecording

pytestmark = pytest.mark.asyncio
CHAT = 800000001
TELEGRAM = TelegramSettings(
    _env_file=None,
    transport="mock",
    bot_username="copilot_demo_bot",
    web_app_url="https://copilot.example.test",
    global_messages_per_second=30,
    per_chat_interval_seconds=0,
    max_attempts=3,
)


class Clock:
    def __init__(self) -> None:
        self.now = datetime.now(UTC)

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **delta) -> None:
        self.now += timedelta(**delta)


async def link_owner(factory, principal, chat: int = CHAT) -> None:
    async with factory() as session:
        service = TelegramLinkService(session)
        token = (await service.issue_token(principal.organization_id, principal.user_id)).token
        await service.consume_start(
            token, telegram_user_id=chat, chat_id=chat, chat_type="private", username="u"
        )
        await service.confirm(principal.organization_id, principal.user_id)


def stack(factory, transport=None, clock=None, settings=TELEGRAM):
    transport = transport or MockTelegramTransport()
    clock = clock or Clock()
    sleeps: list[float] = []

    async def record_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    limiter = TelegramRateLimiter(30, 0, sleep=record_sleep)
    dispatcher = NotificationDispatcher(
        factory, transport, settings, clock=clock, jitter=lambda: 0.5, limiter=limiter
    )
    dispatcher.sleeps = sleeps
    return NotificationWorker(factory, dispatcher, settings, clock=clock), transport, clock


async def outbox_rows(factory):
    async with factory() as session:
        return list((await session.execute(select(NotificationOutbox))).scalars().all())


class SyntheticProvider:
    """Mock AI provider: deterministic structured analysis, no GigaChat call."""

    async def analyze(self, source: SourceDetail) -> AttentionItem:
        return AttentionItem(
            item_id=uuid4(),
            tenant_id=source.tenant_id,
            owner_id=source.owner_id,
            source_id=source.source_id,
            score=91,
            summary="Synthetic urgent summary",
            importance_reason="Synthetic reason",
            next_step="Synthetic next step",
            source_timestamp=source.source_timestamp,
            data_origin=DataOrigin.LIVE,
        )


async def test_end_to_end_mail_analysis_to_mock_telegram(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    async with session_factory() as session:
        source = SourceDetail(
            source_id=uuid4(),
            tenant_id=owner.organization_id,
            owner_id=owner.user_id,
            external_id="synthetic-mail-1",
            source_type="yandex_email",
            title="Synthetic subject",
            content="Synthetic body that must never reach Telegram",
            source_timestamp=datetime.now(UTC),
            source_url=None,
            data_origin=DataOrigin.LIVE,
        )
        workflow = AnalysisWorkflowService(
            PostgresDashboardRepository(session), SyntheticProvider(), "synthetic-mock"
        )
        result = await workflow.run_source(source, owner)
        assert result.analysis.score == 91
    worker, transport, _ = stack(session_factory)
    produced, sent = await worker.run_cycle()
    assert (produced, sent) == (1, 1)
    message = transport.sent[0]
    assert message.chat_id == CHAT
    assert "Срочное письмо" in message.text and "91/100" in message.text
    assert "https://copilot.example.test/sources/" in message.text
    for private in ("Synthetic urgent summary", "Synthetic subject", "Synthetic body"):
        assert private not in message.text
    rows = await outbox_rows(session_factory)
    assert [(row.status, row.attempts, row.telegram_message_id) for row in rows] == [
        ("SENT", 1, message.message_id)
    ]
    # Repeated cycles do not enqueue or send again.
    assert await worker.run_cycle() == (0, 0)
    assert len(transport.sent) == 1


async def test_history_before_linking_is_not_broadcast(session_factory) -> None:
    owner = await create_owner(session_factory)
    await add_analysis(session_factory, owner, score=95)
    await link_owner(session_factory, owner)
    worker, transport, _ = stack(session_factory)
    assert await worker.run_cycle() == (0, 0)
    await add_analysis(session_factory, owner, score=95)
    assert await worker.run_cycle() == (1, 1)


async def test_settings_filter_and_content_modes(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    async with session_factory() as session:
        await NotificationSettingsService(session).save(
            owner.organization_id,
            owner.user_id,
            NotificationSettingsUpdate(min_score=70, content_mode="STANDARD", urgent_enabled=True),
        )
    await add_analysis(session_factory, owner, score=65)
    await add_analysis(session_factory, owner, score=75)
    worker, transport, _ = stack(session_factory)
    assert await worker.run_cycle() == (1, 1)
    assert "Synthetic summary 75" in transport.sent[0].text
    assert "Synthetic subject" not in transport.sent[0].text
    # Disabled after enqueueing → skipped at send time.
    await add_analysis(session_factory, owner, score=85)
    await worker.produce()
    async with session_factory() as session:
        await NotificationSettingsService(session).save(
            owner.organization_id, owner.user_id, NotificationSettingsUpdate(urgent_enabled=False)
        )
    await worker.dispatcher.run_once()
    statuses = sorted(row.status for row in await outbox_rows(session_factory))
    assert statuses == ["SENT", "SKIPPED"]


async def test_mute_and_quiet_hours_defer_then_send(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    worker, transport, clock = stack(session_factory)
    async with session_factory() as session:
        await NotificationSettingsService(session).set_mute(
            owner.organization_id, owner.user_id, clock.now + timedelta(hours=1)
        )
    await add_analysis(session_factory, owner, score=90)
    assert await worker.run_cycle() == (1, 1)
    [row] = await outbox_rows(session_factory)
    assert row.status == "DEFERRED" and row.attempts == 0
    assert abs((row.next_attempt_at - (clock.now + timedelta(hours=1))).total_seconds()) < 1
    assert transport.sent == []
    assert await worker.dispatcher.run_once() == 0  # not due yet
    clock.advance(hours=1, seconds=1)
    assert await worker.dispatcher.run_once() == 1
    assert len(transport.sent) == 1


async def test_retry_backoff_rate_limit_and_failures(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    worker, transport, clock = stack(session_factory)
    transport.failures = [
        TelegramRetryAfter(17),
        TelegramNetworkError("connect", ambiguous=False),
        TelegramNetworkError("read timeout", ambiguous=True),
    ]
    await add_analysis(session_factory, owner, score=90)
    await worker.run_cycle()
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.attempts, row.last_error) == ("RETRY", 0, "rate_limited")
    assert round((row.next_attempt_at - clock.now).total_seconds()) == 17

    clock.advance(seconds=18)
    await worker.dispatcher.run_once()
    assert worker.dispatcher.sleeps and worker.dispatcher.sleeps[0] > 16  # global pause applied
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.attempts, row.last_error) == ("RETRY", 1, "network")
    assert round((row.next_attempt_at - clock.now).total_seconds()) == 30

    clock.advance(seconds=31)
    await worker.dispatcher.run_once()
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.attempts) == ("RETRY", 2)
    assert round((row.next_attempt_at - clock.now).total_seconds()) == 300  # ambiguous

    clock.advance(seconds=301)
    await worker.dispatcher.run_once()
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.attempts, row.sent_at is not None) == ("SENT", 3, True)


async def test_max_attempts_and_permanent_errors(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    worker, transport, clock = stack(session_factory)
    transport.failures = [TelegramServerError("502")] * 3 + [TelegramBadRequest("bad")]
    await add_analysis(session_factory, owner, score=90)
    await worker.run_cycle()
    for _ in range(2):
        clock.advance(hours=1)
        await worker.dispatcher.run_once()
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.attempts, row.last_error) == ("FAILED", 3, "telegram_unavailable")

    async with session_factory() as session:
        await enqueue(
            session, owner.organization_id, owner.user_id, _test(), "test:x", {}, clock.now
        )
        await session.commit()
    await worker.dispatcher.run_once()
    failed = [r for r in await outbox_rows(session_factory) if r.dedup_key == "test:x"][0]
    assert (failed.status, failed.last_error) == ("FAILED", "bad_request")


def _test():
    from copilot_api.notifications.categories import NotificationCategory

    return NotificationCategory.TEST


async def test_blocked_bot_revokes_link_and_cancels_queue(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    worker, transport, clock = stack(session_factory)
    transport.failures = [TelegramForbidden("blocked")]
    async with session_factory() as session:
        await NotificationSettingsService(session).set_mute(
            owner.organization_id, owner.user_id, None
        )
        await enqueue(
            session, owner.organization_id, owner.user_id, _test(), "test:1", {}, clock.now
        )
        await session.commit()
    await worker.dispatcher.run_once()
    async with session_factory() as session:
        await enqueue(
            session, owner.organization_id, owner.user_id, _test(), "test:2", {}, clock.now
        )
        await session.commit()
        link = (await session.execute(select(TelegramLink))).scalar_one()
    assert (link.status, link.close_reason) == ("REVOKED", "blocked")
    await worker.dispatcher.run_once()
    statuses = {
        row.dedup_key: (row.status, row.last_error) for row in await outbox_rows(session_factory)
    }
    assert statuses == {"test:1": ("FAILED", "forbidden"), "test:2": ("CANCELLED", "not_linked")}


async def test_unlink_cancels_pending_notifications(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    worker, transport, _ = stack(session_factory)
    await add_analysis(session_factory, owner, score=90)
    await worker.produce()
    async with session_factory() as session:
        await TelegramLinkService(session).unlink(owner.organization_id, owner.user_id)
    await worker.dispatcher.run_once()
    [row] = await outbox_rows(session_factory)
    assert (row.status, row.last_error) == ("CANCELLED", "not_linked")
    assert transport.sent == []


async def test_worker_restart_reclaims_expired_lease_only(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    worker, transport, clock = stack(session_factory)
    async with session_factory() as session:
        await enqueue(
            session, owner.organization_id, owner.user_id, _test(), "test:lease", {}, clock.now
        )
        await session.commit()
        claimed = await claim_batch(session, limit=10, lease=timedelta(seconds=60), now=clock.now)
    assert len(claimed) == 1  # simulated crash: row stays SENDING
    assert await worker.dispatcher.run_once() == 0
    clock.advance(seconds=61)
    assert await worker.dispatcher.run_once() == 1
    [row] = await outbox_rows(session_factory)
    assert row.status == "SENT" and len(transport.sent) == 1


async def test_multiple_workers_send_each_notification_once(session_factory) -> None:
    owners = [await create_owner(session_factory, email=f"o{i}@example.test") for i in range(3)]
    for index, owner in enumerate(owners):
        await link_owner(session_factory, owner, chat=CHAT + index)
        for score in (81, 82, 83):
            await add_analysis(session_factory, owner, score=score)
    transport = MockTelegramTransport()
    clock = Clock()
    workers = [stack(session_factory, transport, clock)[0] for _ in range(3)]
    await asyncio.gather(*(worker.produce() for worker in workers))
    await asyncio.gather(*(worker.dispatcher.run_once() for worker in workers))
    rows = await outbox_rows(session_factory)
    assert len(rows) == 9 and all(row.status == "SENT" for row in rows)
    assert len(transport.sent) == 9
    assert len({(m.chat_id, m.text) for m in transport.sent}) == 9


async def test_integration_errors_once_per_day(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    await add_connection(session_factory, owner, status="ERROR")
    worker, transport, clock = stack(session_factory)
    assert await worker.run_cycle() == (1, 1)
    assert "Проблема интеграции" in transport.sent[0].text
    assert await worker.run_cycle() == (0, 0)
    clock.advance(days=1)
    assert (await worker.run_cycle())[0] == 1


async def test_morning_digest_is_scheduled_once_and_deterministic(session_factory) -> None:
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    worker, transport, clock = stack(session_factory)
    local = clock.now.astimezone(__import__("zoneinfo").ZoneInfo("Europe/Moscow"))
    at = (local - timedelta(minutes=5)).strftime("%H:%M")
    async with session_factory() as session:
        await NotificationSettingsService(session).save(
            owner.organization_id,
            owner.user_id,
            NotificationSettingsUpdate(
                morning_digest_enabled=True,
                morning_digest_time=at,
                urgent_enabled=False,
                email_enabled=False,
            ),
        )
    await add_analysis(session_factory, owner, score=88)
    assert await worker.run_cycle() == (1, 1)
    text = transport.sent[0].text
    assert "Утренний дайджест" in text and "Новых событий: 1 (Срочно: 1)." in text
    assert calendar_unavailable(text)
    assert await worker.run_cycle() == (0, 0)


def client_for(url: str, principal, telegram: TelegramSettings) -> TestClient:
    app = create_app(
        Settings(_env_file=None, environment="test", database_url=url, session_cookie_secure=False)
    )
    app.state.telegram_settings = telegram
    app.dependency_overrides[get_current_principal] = lambda: principal
    return TestClient(app, headers={"Origin": "http://testserver"})


async def test_settings_and_delivery_api(session_factory, rc5_migrated) -> None:
    owner = await create_owner(session_factory)
    with client_for(rc5_migrated, owner, TELEGRAM) as client:
        defaults = client.get("/api/v1/notifications/settings").json()
        assert defaults["content_mode"] == "MINIMAL" and defaults["muted_until"] is None
        changed = {
            **{k: v for k, v in defaults.items() if k != "muted_until"},
            "morning_digest_enabled": True,
            "timezone": "Asia/Yekaterinburg",
            "quiet_hours_enabled": True,
        }
        saved = client.put("/api/v1/notifications/settings", json=changed)
        assert saved.status_code == 200 and saved.json()["timezone"] == "Asia/Yekaterinburg"
        bad = client.put(
            "/api/v1/notifications/settings", json={**changed, "timezone": "Mars/Base"}
        )
        assert bad.status_code == 422
        muted = client.post("/api/v1/notifications/mute", json={"duration_minutes": 60}).json()
        assert muted["muted_until"] is not None and muted["morning_digest_enabled"] is True
        assert client.delete("/api/v1/notifications/mute").json()["muted_until"] is None
        assert (
            client.post("/api/v1/notifications/mute", json={"duration_minutes": 0}).status_code
            == 422
        )

        caps = client.get("/api/v1/notifications/capabilities").json()
        assert {"id": "Asia/Yekaterinburg", "label": "Екатеринбург (UTC+05:00)"} in caps[
            "timezones"
        ]
        assert any(z["id"] == "Europe/Paris" for z in caps["timezones"])
        meeting = next(c for c in caps["categories"] if c["category"] == "MEETING")
        assert meeting["available"] is False and calendar_unavailable(meeting["reason"])

        assert client.post("/api/v1/notifications/test").status_code == 409
        await link_owner(session_factory, owner)
        sent = client.post("/api/v1/notifications/test")
        assert sent.status_code == 202 and sent.json()["status"] == "SENT"
        history = client.get("/api/v1/notifications/deliveries").json()
        assert [(d["category"], d["status"], d["attempts"]) for d in history] == [
            ("TEST", "SENT", 1)
        ]
        messages = client.get("/api/v1/telegram/mock/messages").json()
        assert len(messages) == 1 and "Тестовое уведомление" in messages[0]["text"]
        codes = [client.post("/api/v1/notifications/test").status_code for _ in range(3)]
        assert codes[-1] == 429

    other = await create_owner(session_factory, email="other@example.test")
    with client_for(rc5_migrated, other, TELEGRAM) as client:
        assert client.get("/api/v1/notifications/deliveries").json() == []
        assert client.get("/api/v1/telegram/mock/messages").json() == []


async def test_live_transport_logs_contain_no_secrets(session_factory, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    owner = await create_owner(session_factory)
    await link_owner(session_factory, owner)
    token = "987654:LIVE-SECRET-not-real"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 5}})

    transport = HttpTelegramTransport(
        token, client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    )
    live = TELEGRAM.model_copy(update={"transport": "live"})
    worker, _, _ = stack(session_factory, transport, settings=live)
    await add_analysis(session_factory, owner, score=90, title="Private subject line")
    assert await worker.run_cycle() == (1, 1)
    for secret in (token, "Private subject line", "Synthetic summary", "never be sent"):
        assert secret not in caplog.text
    async with session_factory() as session:
        count = (
            await session.execute(
                select(func.count())
                .select_from(NotificationOutbox)
                .where(NotificationOutbox.status == DeliveryStatus.SENT.value)
            )
        ).scalar_one()
        await session.execute(update(NotificationOutbox).values(payload={}))
    assert count == 1


async def test_email_deadlines_schedule_dedup_and_replace_without_ai(session_factory) -> None:
    principal = await create_owner(session_factory)
    await link_owner(session_factory, principal)
    worker, transport, clock = stack(session_factory)
    deadline = clock.now + timedelta(hours=12)
    source_id, analysis_id = await add_analysis(
        session_factory,
        principal,
        score=20,
        title="Confidential deadline subject",
        deadline_at=deadline,
        deadline_text="Confidential exact deadline",
    )

    assert await worker.produce() == 2
    assert await worker.produce() == 0
    rows = [row for row in await outbox_rows(session_factory) if row.category == "EMAIL_DEADLINE"]
    assert {row.dedup_key for row in rows} == {
        f"deadline:{analysis_id}:1440",
        f"deadline:{analysis_id}:120",
    }
    assert {row.next_attempt_at for row in rows} == {clock.now, deadline - timedelta(hours=2)}

    clock.advance(seconds=1)
    await worker.dispatcher.run_once()
    assert len(transport.sent) == 1
    assert "Срок из письма" in transport.sent[0].text
    assert "Confidential" not in transport.sent[0].text

    replacement_id = uuid4()
    replacement_deadline = deadline + timedelta(hours=2)
    async with session_factory() as session:
        old = await session.get(AnalysisResult, analysis_id)
        await session.delete(old)
        await session.flush()
        session.add(
            AnalysisResult(
                id=replacement_id,
                organization_id=principal.organization_id,
                owner_id=principal.user_id,
                source_message_id=source_id,
                score=20,
                summary="Replacement",
                importance_reason="Replacement",
                next_step="Replacement",
                deadline_at=replacement_deadline,
                deadline_text="Replacement exact deadline",
                model="fixture",
                data_origin="DEMO",
            )
        )
        await session.commit()
    assert await worker.produce() == 2
    rows = [row for row in await outbox_rows(session_factory) if row.category == "EMAIL_DEADLINE"]
    by_key = {row.dedup_key: row for row in rows}
    assert by_key[f"deadline:{analysis_id}:120"].status == "CANCELLED"
    assert by_key[f"deadline:{replacement_id}:1440"].status == "PENDING"
    assert by_key[f"deadline:{replacement_id}:120"].status == "PENDING"
    assert await worker.produce() == 0


async def test_meeting_ready_notification_preserves_minimal_privacy_and_deletion(
    session_factory,
) -> None:  # noqa: ANN001
    principal = await create_owner(session_factory)
    await link_owner(session_factory, principal)
    worker, transport, clock = stack(session_factory)

    async def add_ready(title: str) -> UUID:
        recording_id = uuid4()
        now = datetime.now(UTC)
        async with session_factory() as session:
            session.add(
                MeetingRecording(
                    id=recording_id,
                    organization_id=principal.organization_id,
                    owner_id=principal.user_id,
                    title=title,
                    file_name="synthetic.wav",
                    audio_format="wav",
                    size_bytes=1000,
                    storage_key=uuid4(),
                    retention_policy="delete_after_processing",
                    status="READY",
                    stage="DONE",
                    provider="mock",
                    transcript_provider="mock",
                    created_at=now,
                    updated_at=now,
                )
            )
            await enqueue(
                session,
                principal.organization_id,
                principal.user_id,
                NotificationCategory.MEETING_READY,
                f"meeting_ready:{recording_id}:1",
                {"recording_id": str(recording_id), "title": title},
            )
            await session.commit()
        return recording_id

    await add_ready("Confidential synthetic meeting title")
    clock.advance(seconds=1)
    await worker.dispatcher.run_once()
    rows = await outbox_rows(session_factory)
    assert len(transport.sent) == 1, [(row.status, row.last_error) for row in rows]
    text = transport.sent[0].text
    assert "Протокол встречи готов" in text
    assert "Confidential synthetic meeting title" not in text
    assert "/meetings/" in text

    deleted = await add_ready("Deleted meeting")
    async with session_factory() as session:
        recording = await session.get(MeetingRecording, deleted)
        await session.delete(recording)
        await session.commit()
    clock.advance(seconds=1)
    await worker.dispatcher.run_once()
    assert len(transport.sent) == 1

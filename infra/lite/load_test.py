"""Injected only via stdin into a freshly provisioned internal disposable test stack."""

import asyncio
import concurrent.futures
import json
import math
import shutil
import socket
import tempfile
import time
from pathlib import Path


async def sync_probe(owner):
    from datetime import UTC, datetime

    from copilot_api.core.config import Settings
    from copilot_api.infrastructure.calendar.mock import MockCalendarProvider
    from copilot_api.infrastructure.credentials import CredentialCipher
    from copilot_api.infrastructure.database.engine import (
        create_database_engine,
        create_session_factory,
    )
    from copilot_api.infrastructure.database.repository import (
        PostgresDashboardRepository,
    )
    from copilot_api.infrastructure.yandex_imap import MailboxBatch, MailboxMessage
    from copilot_api.schemas.auth import Principal
    from copilot_api.schemas.common import DataOrigin
    from copilot_api.services.calendar import CalendarService
    from copilot_api.services.maintenance import cleanup_expired_sessions
    from copilot_api.services.yandex_mail import YandexMailService

    class Inbox:
        data_origin = DataOrigin.DEMO

        async def verify_credentials(self, *args, **kwargs):
            pass

        async def fetch_new(
            self, username, password, folder, uid_validity, last_uid, limit
        ):
            return MailboxBatch(
                uid_validity="42",
                messages=[]
                if last_uid
                else [
                    MailboxMessage(
                        uid=1,
                        uid_validity="42",
                        external_id="42:1",
                        subject="Fixture",
                        content="Disposable",
                        timestamp=datetime.now(UTC),
                    )
                ],
            )

    s = Settings()
    assert (
        s.deployment_profile == "lite"
        and not s.gigachat_enabled
        and not s.calendar_write_enabled
    )
    assert s.database_url.get_secret_value().endswith("@postgres:5432/closed")
    engine = create_database_engine(s)
    factory = create_session_factory(engine)
    p = Principal(**owner)
    try:
        async with factory() as db:
            cipher = CredentialCipher(s.credential_encryption_key)
            mail = YandexMailService(
                db, PostgresDashboardRepository(db), Inbox(), cipher, {"INBOX"}
            )
            await mail.connect(p, p.email, "synthetic-only", "INBOX")
            assert (await mail.sync(p, None)).imported_messages == 1
            cal = CalendarService(db, MockCalendarProvider(), cipher, s)
            await cal.connect(p, p.email, "synthetic-only")
            await cal.verify(p)
            await cal.select_calendars(p, ["mock-work"])
            await cal.sync(p)
            await cleanup_expired_sessions(factory)
    finally:
        await engine.dispose()


def benchmark(site, pem, accounts):
    original = socket.getaddrinfo

    def resolve(host, port, *a, **kw):
        if host == "localhost":
            host, port = "caddy", 443
        return original(host, port, *a, **kw)

    socket.getaddrinfo = resolve
    clients = []
    with tempfile.NamedTemporaryFile("w") as ca:
        ca.write(pem + "\n")
        ca.flush()
        for row in accounts:
            clients.append(site("https://localhost:8443", Path(ca.name)))
    users = [
        json.loads(c.request("/api/v1/auth/login", row))
        for c, row in zip(clients, accounts, strict=True)
    ]
    assert len({u["user_id"] for u in users}) == 5
    clients[0].request(
        "/api/v1/settings",
        {"action": "toggle", "key": "local", "enabled": True, "confirmed": True},
        method="PUT",
        code=409,
    )
    clients[1].request("/api/v1/settings/resources", code=403)
    clients[0].request(
        "/api/v1/settings", {"action": "wizard", "step": 3}, method="PUT"
    )

    def dashboard(c):
        start = time.perf_counter()
        json.loads(c.request("/api/v1/dashboard"))
        return (time.perf_counter() - start) * 1000

    idle = []
    for _ in range(3):
        idle.append(dashboard(clients[0]))
    results = []
    start = time.monotonic()
    stop = start + 1800

    def load(c):
        while time.monotonic() < stop:
            results.append(dashboard(c))
            time.sleep(2)

    with concurrent.futures.ThreadPoolExecutor(5) as pool:
        jobs = [pool.submit(load, c) for c in clients]
        asyncio.run(sync_probe(users[-1]))
        for job in jobs:
            job.result()
    results.sort()
    duration = time.monotonic() - start
    assert len(results) >= 1500 and duration >= 1800

    def pct(q):
        return round(results[math.ceil(q * len(results)) - 1], 2)

    report = {
        "duration_seconds": round(duration, 2),
        "requests": len(results),
        "single_ms": idle,
        "p50_ms": pct(0.5),
        "p95_ms": pct(0.95),
        "p99_ms": pct(0.99),
        "max_ms": max(results),
        "free_mib": shutil.disk_usage("/").free // 1048576,
        "users": 5,
        "mock_sync": True,
    }
    print("REPORT " + json.dumps(report), flush=True)

"""Injected only via stdin into a freshly provisioned internal disposable test stack."""

import asyncio
import json
import math
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path


async def sync_probe(owner, stage=lambda _: None):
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
            stage("mail_connect")
            await mail.connect(p, p.email, "synthetic-only", "INBOX")
            stage("mail_sync")
            assert (await mail.sync(p, None)).imported_messages == 1
            cal = CalendarService(db, MockCalendarProvider(), cipher, s)
            stage("calendar_connect")
            await cal.connect(p, p.email, "synthetic-only")
            stage("calendar_verify")
            await cal.verify(p)
            stage("calendar_select")
            await cal.select_calendars(p, ["mock-work"])
            stage("calendar_sync")
            await cal.sync(p)
            stage("maintenance")
            await cleanup_expired_sessions(factory)
    finally:
        await engine.dispose()


def summary(values):
    ordered = sorted(values)

    def pct(q):
        return round(ordered[math.ceil(q * len(ordered)) - 1], 2) if ordered else 0

    return {
        "requests": len(ordered),
        "p50_ms": pct(0.50),
        "p95_ms": pct(0.95),
        "p99_ms": pct(0.99),
        "max_ms": max(ordered, default=0),
    }


def benchmark(site, pem, accounts, seconds=1800):
    if seconds not in (120, 1800) or len(accounts) != 5:
        raise ValueError("Invalid benchmark parameters")
    started = None
    samples = []
    counts = [0] * 5
    errors = []
    lock = threading.Lock()
    done = threading.Event()
    sync_done = threading.Event()
    stage = "login"
    idle = []

    def emit(kind):
        elapsed = 0 if started is None else time.monotonic() - started
        with lock:
            report = {
                **summary(samples),
                "duration_seconds": round(elapsed, 2),
                "remaining": max(0, math.ceil(seconds - elapsed)),
                "errors": len(errors),
                "stage": stage,
                "users": 5,
                "per_user": counts.copy(),
                "mock_sync": sync_done.is_set(),
                "free_mib": shutil.disk_usage("/").free // 1048576,
                "single_ms": idle.copy(),
                "failure": errors[0] if errors else "none",
            }
            print(kind + " " + json.dumps(report), flush=True)

    def fail(error):
        with lock:
            errors.append(error)
        done.set()

    def progress(label):
        nonlocal stage
        stage = label
        emit("STEP")

    original = socket.getaddrinfo

    def resolve(host, port, *a, **kw):
        if host == "localhost":
            host, port = "caddy", 443
        return original(host, port, *a, **kw)

    def dashboard(c):
        begin = time.perf_counter()
        json.loads(c.request("/api/v1/dashboard"))
        return (time.perf_counter() - begin) * 1000

    def load(i, c):
        try:
            while not done.is_set() and time.monotonic() < stop:
                ms = dashboard(c)
                with lock:
                    samples.append(ms)
                    counts[i] += 1
                    latest[i] = time.monotonic()
                done.wait(min(2, max(0, stop - time.monotonic())))
        except BaseException as exc:  # noqa: BLE001 - report thread exits including HTTP SystemExit without private details
            fail(
                "http_timeout"
                if isinstance(getattr(exc, "reason", exc), TimeoutError)
                else "dashboard"
            )

    def sync():
        try:

            async def bounded():
                async with asyncio.timeout(90):
                    await sync_probe(users[-1], progress)

            asyncio.run(bounded())
            sync_done.set()
            progress("load")
        except BaseException as exc:  # noqa: BLE001 - report thread exits including HTTP SystemExit without private details
            fail("sync_timeout" if isinstance(exc, TimeoutError) else "sync")

    socket.getaddrinfo = resolve
    try:
        emit("STEP")
        with tempfile.TemporaryDirectory() as directory:
            ca = Path(directory) / "root.crt"
            ca.write_text(pem + "\n", encoding="ascii")
            clients = [site("https://localhost:8443", ca) for _ in accounts]
        users = []
        for c, row in zip(clients, accounts, strict=True):
            users.append(json.loads(c.request("/api/v1/auth/login", row)))
            emit("STEP")
        if len({u["user_id"] for u in users}) != 5:
            raise RuntimeError("Login isolation")
        progress("permissions")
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
        progress("single")
        for _ in range(3):
            idle.append(dashboard(clients[0]))
        started = time.monotonic()
        stop = started + seconds
        latest = [started] * 5
        previous = started
        last_wall = time.time()
        next_tick = started + 30
        progress("sync")
        workers = [
            threading.Thread(target=load, args=(i, c), daemon=True)
            for i, c in enumerate(clients)
        ]
        workers.append(threading.Thread(target=sync, daemon=True))
        for worker in workers:
            worker.start()
        while not done.wait(0.25):
            now = time.monotonic()
            wall = time.time()
            if now - previous > 45 or wall - last_wall > 45:
                fail("clock_gap")
            elif now - min(latest) > 45:
                fail("user_stalled")
            elif not sync_done.is_set() and now - started > 105:
                fail("sync_timeout")
            previous, last_wall = now, wall
            if now >= next_tick:
                emit("PROGRESS")
                next_tick += 30
            if now >= stop and not any(w.is_alive() for w in workers):
                break
        if not errors and (
            not sync_done.is_set()
            or min(counts) == 0
            or len(samples) < math.ceil(1500 * seconds / 1800)
            or time.monotonic() - started < seconds
        ):
            fail("incomplete")
        if errors:
            raise RuntimeError("Benchmark stopped")
        stage = "complete"
        emit("REPORT")
    except BaseException:  # noqa: BLE001 - sanitize setup and worker failures before exiting
        if not errors:
            fail("setup")
        emit("FAILED")
        raise SystemExit(1) from None
    finally:
        done.set()
        socket.getaddrinfo = original

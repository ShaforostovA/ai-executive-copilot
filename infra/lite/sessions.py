"""Verify the closed stack, with two new users only on a fresh database."""

import getpass
import http.cookiejar
import json
import os
import re
import secrets
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path


def run(*a, **kwargs):
    return subprocess.run(a, check=True, **kwargs)


def ensure(value, why):
    if not value:
        raise SystemExit(why)


class Site:
    def __init__(self, base, cert):
        self.base = base
        self.cookies = http.cookiejar.CookieJar()
        ctx = ssl.create_default_context(cafile=str(cert))
        self.browser = urllib.request.build_opener(
            urllib.request.ProxyHandler({}),
            urllib.request.HTTPSHandler(context=ctx),
            urllib.request.HTTPCookieProcessor(self.cookies),
        )

    def request(self, route, body=None, method=None, code=200):
        req = urllib.request.Request(
            self.base + route,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Origin": self.base, "Content-Type": "application/json"},
            method=method,
        )
        try:
            response = self.browser.open(req, timeout=10)
        except urllib.error.HTTPError as error:
            response = error
        with response:
            ensure(
                response.status == code,
                f"{route}: HTTP {response.status}, expected {code}",
            )
            return response.read()

    def ready(self):
        for _ in range(60):
            try:
                if json.loads(self.request("/readyz"))["checks"]["database"] == "ok":
                    break
            except (OSError, SystemExit):
                time.sleep(2)
        else:
            raise SystemExit("HTTPS readiness failed")
        ensure(json.loads(self.request("/healthz"))["status"] == "ok", "healthz failed")
        ensure(b"<html" in self.request("/").lower(), "PWA shell missing")


def verify(stack, cert, port, local=False, health_only=False):
    base = f"https://localhost:{port}"
    a, b = Site(base, cert), Site(base, cert)
    a.ready()
    me = "/api/v1/auth/me"
    a.request(me, code=401)
    if health_only:
        print("HTTPS_READY")
        return

    def count():
        return subprocess.check_output(
            [
                *stack,
                "exec",
                "-T",
                "postgres",
                "sh",
                "-ec",
                'psql -XAt -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "select count(*) from users"',
            ],
            text=True,
        ).strip()

    resume = sys.argv[1:] == ["resume"]
    ensure(
        sys.stdin.isatty() and sys.stderr.isatty(),
        "Requires interactive SSH with a terminal",
    )
    ensure(
        count() == ("2" if resume else "0"),
        "Unexpected account count. Use Resume only for two existing accounts.",
    )
    credentials = []
    for n in (1, 2):
        if local:
            email = f"owner{n}@example.test"
            password = secrets.token_urlsafe(27)
        else:
            email = input(f"Owner {n} email: ").strip().lower()
            password = getpass.getpass(
                "Password: " if resume else "New password (12+): "
            )
            if not resume:
                ensure(getpass.getpass("Repeat: ") == password, "Mismatch")
        ensure(
            re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email)
            and len(email) <= 254
            and len(password) >= 12
            and password.strip() == password,
            "Invalid email or password",
        )
        ensure(not any(c["email"] == email for c in credentials), "Duplicate email")
        credentials.append(
            {"email": email, "password": password, "organization_slug": "local-live"}
        )
    # Never use the administrator reset command. Both inserts are one transaction.
    insert = """import asyncio,json,sys
from copilot_api.core.config import Settings
from copilot_api.core.security import hash_password
from copilot_api.infrastructure.database.engine import create_database_engine, create_session_factory
from copilot_api.infrastructure.database.models import User,Organization
from sqlalchemy import text
async def create():
    db=create_database_engine(Settings())
    try:
        async with create_session_factory(db)() as session:
            await session.execute(text('lock table users in exclusive mode'))
            if await session.scalar(text('select count(*) from users')): raise SystemExit(2)
            org=Organization(slug='local-live',name='Closed')
            session.add(org)
            await session.flush()
            for i,item in enumerate(json.load(sys.stdin)):
                session.add(User(access_role="system" if i==0 else "user",organization_id=org.id,email=item['email'],password_hash=hash_password(item['password']),is_active=True))
            await session.commit()
    finally: await db.dispose()
asyncio.run(create())"""
    if not resume:
        run(
            *stack,
            "exec",
            "-T",
            "api",
            "python",
            "-c",
            insert,
            input=json.dumps(credentials).encode(),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    ids = []
    for client, creds in zip((a, b), credentials):
        client.request("/api/v1/auth/login", creds)
        ids.append(json.loads(client.request(me))["user_id"])
    ensure(ids[0] != ids[1], "Session collision")
    settings = "/api/v1/settings"
    ensure(json.loads(a.request(settings))["role"] == "system", "Admin role missing")
    snapshot = json.loads(a.request(settings + "/resources"))
    ensure(
        snapshot.get("host") and snapshot.get("profile") == "lite",
        "Missing host metrics",
    )
    ensure(
        snapshot["postgres"] == "ok",
        "Database not ready",
    )
    b.request(settings + "/resources", code=403)
    ensure(json.loads(b.request(settings))["role"] == "user", "Unexpected admin")
    for client in (a, b):
        dashboard = json.loads(client.request("/api/v1/dashboard"))
        ensure(
            not dashboard["attention_items"] and dashboard["data_origin"] == "LIVE",
            "Workspace not empty LIVE",
        )
    run(*stack, "restart", "postgres", "api", "frontend", "caddy")
    a.ready()
    ensure(
        [json.loads(c.request(me))["user_id"] for c in (a, b)] == ids,
        "Session persistence failed",
    )
    ensure(
        json.loads(a.request(settings))["role"] == "system", "Role lost after restart"
    )
    b.request(settings + "/resources", code=403)
    a.request("/api/v1/auth/logout", {}, code=204)
    a.request(me, code=401)
    ensure(json.loads(b.request(me))["user_id"] == ids[1], "Logout isolation failed")
    b.request("/api/v1/auth/logout", {}, code=204)
    Path("/etc/copilot-closed/session-check.ok").write_text("verified")
    print("HTTPS_EMPTY_LIVE_TWO_OWNERS_RESTART_OK")


if __name__ == "__main__":
    os.chdir("/opt/copilot-closed")
    stack = [
        "docker",
        "compose",
        "--env-file",
        "/etc/copilot-closed/closed.env",
        "-p",
        "copilot-lite",
        "-f",
        "infra/compose.prod.yml",
        "-f",
        "infra/compose.closed.yml",
        "-f",
        "infra/compose.lite.yml",
        "-f",
        "infra/compose.lite-host.yml",
    ]
    verify(
        stack,
        Path("/etc/copilot-closed/root.crt"),
        8443,
        health_only=sys.argv[1:] == ["health"],
    )

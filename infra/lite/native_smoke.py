"""Production-mode API smoke with temporary PostgreSQL and a private loopback certificate.

Run after the frontend build with Python 3.13 and the PostgreSQL bin directory as argument.
This does not qualify the Docker stack or replace the 30-minute test.
"""

import base64
import ipaddress
import json
import os
import secrets
import socket
import subprocess as sp
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sessions import Site, ensure

root = Path(__file__).resolve().parents[2]


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def generate_tls(tmp):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=2))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
            ),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    (tmp / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "key.pem").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
    (tmp / "key.pem").chmod(0o600)


def smoke(tmp, bin_dir):
    ensure((root / "frontend/dist/index.html").is_file(), "Build frontend first")
    pg_port = port()
    sp.run(
        [bin_dir / ("postgres.exe" if os.name == "nt" else "postgres"), "--version"],
        check=True,
    )
    pw = secrets.token_hex(32)
    folder = tmp / "data"
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("COPILOT_", "PG", "PYTHONPATH", "GIGACHAT_"))
    }
    env.update(
        PYTHONPATH=str(root / "backend/src"),
        PYTHONUTF8="1",
        PYTHONDONTWRITEBYTECODE="1",
    )

    def pg(cmd, *args):
        return [bin_dir / (cmd + ".exe" if os.name == "nt" else cmd), *args]

    pwd = tmp / "pwd"
    pwd.write_text(pw)
    pwd.chmod(0o600)
    init = sp.run(
        pg(
            "initdb",
            "-D",
            folder,
            "-U",
            "tester",
            "--pwfile",
            pwd,
            "--auth=scram-sha-256",
            "--no-locale",
            "-E",
            "UTF8",
        ),
        env=env,
        check=True,
        capture_output=True,
    )
    if init.stderr:
        print(init.stderr.decode(errors="replace").replace(pw, "***"), file=sys.stderr)
    ensure(
        (folder / "PG_VERSION").is_file() and (folder / "postgresql.conf").is_file(),
        "Cluster initialization failed",
    )
    pwd.unlink()
    with (tmp / "process.log").open("wb") as log:
        pgproc = sp.Popen(
            pg("postgres", "-D", folder, "-h", "127.0.0.1", "-p", str(pg_port)),
            env=env,
            stdout=log,
            stderr=log,
        )
        try:
            for _ in range(120):
                ensure(pgproc.poll() is None, "Disposable PostgreSQL exited")
                pid = folder / "postmaster.pid"
                if pid.exists() and "ready" in pid.read_text():
                    break
                time.sleep(0.2)
            else:
                raise RuntimeError("No disposable database")
            api_port = port()
            base = f"https://127.0.0.1:{api_port}"
            env.update(
                COPILOT_DATABASE_URL=f"postgresql+asyncpg://tester:{pw}@127.0.0.1:{pg_port}/postgres",
                COPILOT_ENVIRONMENT="production",
                COPILOT_SESSION_COOKIE_SECURE="true",
                COPILOT_ALLOWED_ORIGINS=base,
                COPILOT_DEPLOYMENT_PROFILE="lite",
                COPILOT_CREDENTIAL_ENCRYPTION_KEY=base64.urlsafe_b64encode(
                    secrets.token_bytes(32)
                ).decode(),
                COPILOT_YANDEX_IMAP_HOST="127.0.0.1",
                COPILOT_CALENDAR_CALDAV_BASE_URL="https://127.0.0.1",
                COPILOT_TRANSCRIPTION_PROVIDER="disabled",
                COPILOT_TRANSCRIPTION_MINUTES_EXTRACTOR="none",
                COPILOT_TRANSCRIPTION_STORAGE_DIR=str(tmp / "audio"),
                COPILOT_AI_USAGE_DIR=str(tmp / "usage"),
                COPILOT_PILOT_BUDGET_DIR=str(tmp / "budget"),
                COPILOT_HOST_METRICS_PATH=str(tmp / "absent.json"),
            )

            def run(*args, **kwargs):
                sp.run(
                    [sys.executable, *args],
                    env=env,
                    check=True,
                    stdout=log,
                    stderr=log,
                    cwd=tmp,
                    **kwargs,
                )

            # Absolute migration path and no project .env loading.
            ini = (root / "backend/alembic.ini").read_text()
            ini = "\n".join(
                "script_location = " + (root / "backend/alembic").as_posix()
                if line.startswith("script_location")
                else line
                for line in ini.splitlines()
            )
            (tmp / "alembic.ini").write_text(ini)
            run("-m", "alembic", "upgrade", "head")
            users = []
            for n in range(2):
                login = {
                    "organization_slug": "local-live",
                    "email": f"local{n}@example.test",
                    "password": secrets.token_urlsafe(27),
                }
                users.append(login)
                env.update(
                    COPILOT_ADMIN_ORGANIZATION_SLUG="local-live",
                    COPILOT_ADMIN_ORGANIZATION_NAME="Private",
                    COPILOT_ADMIN_EMAIL=login["email"],
                    COPILOT_ADMIN_PASSWORD=login["password"],
                )
                run(root / "backend/scripts/create_initial_user.py")
            for key in list(env):
                if key.startswith("COPILOT_ADMIN_"):
                    del env[key]
            run(
                root / "backend/scripts/bootstrap_system_admin.py",
                input=b"local-live\nlocal0@example.test\n",
            )
            generate_tls(tmp)
            clients = [Site(base, tmp / "cert.pem") for _ in users]
            app = (
                "from copilot_api.main import app\nfrom starlette.staticfiles import StaticFiles\napp.mount('/',StaticFiles(directory="
                + repr(str(root / "frontend/dist"))
                + ",html=True))\n"
            )
            (tmp / "smoke_app.py").write_text(app, encoding="utf-8")
            for turn in range(2):
                api = sp.Popen(
                    [
                        sys.executable,
                        "-m",
                        "uvicorn",
                        "smoke_app:app",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(api_port),
                        "--ssl-keyfile",
                        "key.pem",
                        "--ssl-certfile",
                        "cert.pem",
                    ],
                    env=env,
                    cwd=tmp,
                    stdout=log,
                    stderr=log,
                )
                try:
                    for _ in range(100):
                        ensure(api.poll() is None, "Local API exited")
                        try:
                            clients[0].request("/healthz")
                            break
                        except OSError:
                            time.sleep(0.2)
                    else:
                        raise RuntimeError("API did not start")
                    first, second = clients
                    first.ready()
                    for i, client in enumerate(clients):
                        if turn == 0:
                            client.request("/api/v1/auth/me", code=401)
                            client.request("/api/v1/auth/login", users[i])
                            ensure(
                                all(c.secure for c in client.cookies)
                                and len(client.cookies) > 0,
                                "Secure cookie missing",
                            )
                        ensure(
                            json.loads(client.request("/api/v1/auth/me"))["email"]
                            == users[i]["email"],
                            "Session owner mismatch",
                        )
                        dash = json.loads(client.request("/api/v1/dashboard"))
                        ensure(
                            dash["data_origin"] == "LIVE"
                            and not dash["attention_items"],
                            "Expected empty LIVE",
                        )
                    path = "/api/v1/settings"
                    snapshot = json.loads(first.request(path + "/resources"))
                    ensure(
                        snapshot["profile"] == "lite"
                        and snapshot["host"] is None
                        and snapshot["postgres"] == "ok",
                        "Unexpected telemetry",
                    )
                    ensure(
                        snapshot["tasks"]["index"] == "Выключено", "Unexpected worker"
                    )
                    print(
                        "Verified HTTPS, two sessions and PostgreSQL on pass", turn + 1
                    )
                    second.request(path + "/resources", code=403)
                    second.request(
                        path, {"action": "wizard", "step": 3}, method="PUT", code=403
                    )
                    try:
                        first.browser.open(
                            urllib.request.Request(
                                base + path,
                                data=b'{"action":"wizard","step":2}',
                                headers={
                                    "Origin": "https://untrusted.invalid",
                                    "Content-Type": "application/json",
                                },
                                method="PUT",
                            ),
                            timeout=5,
                        ).close()
                    except urllib.error.HTTPError as error:
                        error.close()
                        ensure(error.code == 403, "Unexpected Origin rejection status")
                    else:
                        raise RuntimeError("Cross-origin write was accepted")
                    if turn == 0:
                        first.request(
                            path, {"action": "wizard", "step": 4}, method="PUT"
                        )
                        first.request(
                            path,
                            {
                                "action": "toggle",
                                "key": "local",
                                "enabled": True,
                                "confirmed": True,
                            },
                            method="PUT",
                            code=409,
                        )
                    else:
                        state = json.loads(first.request(path))
                        ensure(
                            state["preferences"]["step"] == 4
                            and not any(m["enabled"] for m in state["modules"]),
                            "Lost settings",
                        )
                        ensure(
                            not json.loads(second.request(path))["preferences"].get(
                                "step"
                            ),
                            "Cross-user data",
                        )
                        first.request("/api/v1/auth/logout", {}, code=204)
                        first.request("/api/v1/auth/me", code=401)
                        second.request("/api/v1/auth/me")
                finally:
                    api.terminate()
                    api.wait(timeout=20)
                if turn == 0:
                    sp.run(
                        pg("pg_ctl", "-D", folder, "-m", "fast", "-w", "stop"),
                        env=env,
                        check=True,
                        stdout=log,
                    )
                    pgproc.wait(timeout=20)
                    ensure(not pid.exists(), "Server did not stop cleanly")
                    pgproc = sp.Popen(
                        pg(
                            "postgres",
                            "-D",
                            folder,
                            "-h",
                            "127.0.0.1",
                            "-p",
                            str(pg_port),
                        ),
                        env=env,
                        stdout=log,
                        stderr=log,
                    )
                    for _ in range(120):
                        ensure(pgproc.poll() is None, "Database restart failed")
                        if pid.exists() and "ready" in pid.read_text():
                            break
                        time.sleep(0.2)
                    else:
                        raise RuntimeError("Database restart timed out")
            print("LOCAL_TLS_POSTGRES_RESTART_EMPTY_LIVE_OK")
        finally:
            if pgproc.poll() is None:
                sp.run(
                    pg("pg_ctl", "-D", folder, "-m", "fast", "-w", "stop"),
                    env=env,
                    check=True,
                    stdout=log,
                )
            pgproc.wait(timeout=20)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as work:
        smoke(Path(work), Path(sys.argv[1]).resolve())

"""Opt-in local test. Never use a supplied database URL."""

import json
import os
import secrets
import socket
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path

from cryptography.fernet import Fernet


@unittest.skipUnless(
    os.getenv("COPILOT_RESTORE_TEST_BIN"),
    "Set COPILOT_RESTORE_TEST_BIN to a local PostgreSQL bin folder",
)
class Restore(unittest.TestCase):
    def test_from_scratch(self):
        bins = Path(os.environ["COPILOT_RESTORE_TEST_BIN"]).resolve()
        backend = Path(__file__).resolve().parents[2] / "backend"
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            data = folder / "data"
            password = secrets.token_hex(18)
            password_file = folder / "init"
            password_file.write_text(password + "\n", encoding="ascii")
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith(("PG", "COPILOT_"))
            }
            env.update(
                PGHOST="127.0.0.1",
                PGPORT=str(port),
                PGUSER="tester",
                PGPASSWORD=password,
            )

            def run(tool, *args, sql=None):
                return sp.check_output(
                    [bins / (tool + (".exe" if os.name == "nt" else "")), *args],
                    cwd=folder,
                    env=env,
                    input=sql,
                    text=True,
                    stderr=sp.PIPE,
                    timeout=90,
                ).strip()

            run(
                "initdb",
                "-D",
                data,
                "-U",
                "tester",
                "--pwfile",
                password_file,
                "--auth=scram-sha-256",
                "--no-locale",
                "-E",
                "UTF8",
            )
            import time

            server = sp.Popen(
                [
                    bins / ("postgres.exe" if os.name == "nt" else "postgres"),
                    "-D",
                    data,
                    "-h",
                    "127.0.0.1",
                    "-p",
                    str(port),
                ],
                env=env,
                stdout=sp.DEVNULL,
                stderr=sp.DEVNULL,
            )
            try:
                for _ in range(100):
                    self.assertIsNone(server.poll())
                    pid = data / "postmaster.pid"
                    if pid.exists() and "ready" in pid.read_text():
                        break
                    time.sleep(0.15)
                else:
                    self.fail("Disposable server failed to start")
                for db in ["original", "restored"]:
                    run("createdb", "-h", "127.0.0.1", "-p", str(port), db)
                env["COPILOT_DATABASE_URL"] = (
                    f"postgresql+asyncpg://tester:{password}@127.0.0.1:{port}/original"
                )
                sp.run(
                    [sys.executable, "-m", "alembic", "upgrade", "head"],
                    cwd=backend,
                    env=env,
                    check=True,
                    capture_output=True,
                    timeout=60,
                )
                cipher = Fernet(Fernet.generate_key())
                marker = secrets.token_bytes(12)
                token = cipher.encrypt(marker).decode()
                sql = """insert into organizations(id,slug,name) values(gen_random_uuid(),'fixture','Fixture');
                insert into users(id,organization_id,email,password_hash,is_active,access_role,preferences)
                select gen_random_uuid(),id,'fixture@example.test','unused',true,'system',
                '{"timezone":"Asia/Omsk","start_minute":30,"weekdays":[0,5]}' from organizations;
                insert into control_events(action) values('wizard');
                update system_policy set config=jsonb_build_object('keys',jsonb_build_object('fixture','TOKEN'::text));"""
                run(
                    "psql",
                    "-XAt",
                    "-v",
                    "ON_ERROR_STOP=1",
                    "-d",
                    "original",
                    sql=sql.replace("TOKEN", token),
                )
                run("pg_dump", "-Fc", "-f", "database.dump", "original")
                run(
                    "pg_restore",
                    "-d",
                    "restored",
                    "--exit-on-error",
                    "--no-owner",
                    "--no-acl",
                    "database.dump",
                )
                query = """select version_num from alembic_version;
                select id,access_role,preferences from users;
                select action from control_events;
                select config->'keys'->>'fixture' from system_policy;"""

                def snapshot(db):
                    return run(
                        "psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-d", db, sql=query
                    ).splitlines()

                original = snapshot("original")
                restored = snapshot("restored")
                self.assertTrue(original == restored)
                self.assertEqual(restored[0], "lite_20261223_01")
                _, role, preferences = restored[1].split("|")
                self.assertEqual(role, "system")
                self.assertEqual(
                    json.loads(preferences),
                    {"timezone": "Asia/Omsk", "start_minute": 30, "weekdays": [0, 5]},
                )
                self.assertEqual(restored[2], "wizard")
                self.assertTrue(cipher.decrypt(restored[3].encode()) == marker)
            finally:
                if server.poll() is None:
                    run("pg_ctl", "-D", data, "-m", "fast", "-w", "stop")
                server.wait(timeout=30)

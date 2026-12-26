import json
import os
import shutil
import subprocess as sp
import sys
import tempfile
import unittest
from pathlib import Path

import switch_preferences as sw

HERE = Path(__file__).resolve().parent
INFRA = HERE.parent


@unittest.skipUnless(shutil.which("docker"), "Docker CLI required")
class ReadOnly(unittest.TestCase):
    def test_composed_policy(self):
        aliases = {
            "copilot-" + k + ":lite-23": "copilot-" + k + ":prefs-test"
            for k in ("api", "frontend")
        }
        original = {
            key: (INFRA.parent / key).read_bytes() for key in (sw.HOST, sw.BACKUP)
        }
        enabled = sw.read_overlay(
            sw.render(original, aliases), aliases["copilot-api:lite-23"]
        )
        with tempfile.TemporaryDirectory() as folder:
            overlay = Path(folder) / "read.yml"
            overlay.write_bytes(enabled[sw.HOST])
            env = {
                k: v
                for k, v in os.environ.items()
                if not k.startswith(("COPILOT_", "COMPOSE_", "POSTGRES_"))
            }
            env.update(
                POSTGRES_USER="closed",
                POSTGRES_DB="closed",
                POSTGRES_PASSWORD="test",
                CREDENTIAL_ENCRYPTION_KEY="test",
                APP_VERSION="lite-23",
                DOMAIN="localhost",
                ACME_EMAIL="local@example.invalid",
            )
            args = ["docker", "compose", "-p", "validation", "--env-file", os.devnull]
            for part in ("prod", "closed", "lite"):
                args += ["-f", str(INFRA / f"compose.{part}.yml")]
            config = json.loads(
                sp.check_output(
                    [*args, "-f", overlay, "config", "--format", "json"], env=env
                )
            )

        def verify(*mode):
            return sp.run(
                [sys.executable, HERE / "guard.py", *mode],
                input=json.dumps(config).encode(),
                capture_output=True,
                check=False,
            ).returncode

        self.assertNotEqual(verify(), 0)
        self.assertEqual(verify("--yandex-read"), 0)
        api = config["services"]["api"]
        for key, value in [
            ("CALENDAR_WRITE_ENABLED", "true"),
            ("YANDEX_IMAP_HOST", "example.com"),
            ("GIGACHAT_ENABLED", "true"),
            ("YANDEX_RELAY", "0"),
        ]:
            old = api["environment"]["COPILOT_" + key]
            api["environment"]["COPILOT_" + key] = value
            self.assertNotEqual(verify("--yandex-read"), 0)
            api["environment"]["COPILOT_" + key] = old
        config["services"]["yandex-gate"]["ports"] = [{"target": 8443}]
        self.assertNotEqual(verify("--yandex-read"), 0)

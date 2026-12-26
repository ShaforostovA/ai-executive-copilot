"""Only local archive and simulated switch checks. No Docker or VPS operations."""

import json
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import call, patch

import isolated
import preferences_update as update
import switch_preferences as switch
from image_chain import archive_images

OLD = (
    Path(__file__).resolve().parents[3]
    / "lite23"
    / ".release-smoke"
    / ("offline-lite-" + update.BASE[:12])
)


class TestUpdate(unittest.TestCase):
    def test_health_command_is_read_only(self):
        import shutil
        import subprocess
        from unittest.mock import Mock

        c = Mock()
        sha = "sha256:" + "a" * 64
        images = {k: [sha, sha, []] for k in isolated.NAMES}
        update.verify_remote(
            c,
            {
                "aliases": {k: k for k in images},
                "before": images,
                "after": images,
                "pin": "a" * 64,
            },
        )
        command = c.remote.call_args.args[0]
        self.assertIn("127.0.0.1:8443", command)
        self.assertNotIn("docker compose up", command)
        self.assertNotIn("closed.env", command)
        shell = Path(shutil.which("git")).parent.parent / "bin/bash.exe"
        if shell.is_file():
            subprocess.run([shell, "-n", "-c", command], check=True)

    def test_rollback_on_unhealthy_update(self):
        with patch.object(
            switch, "switch", side_effect=[RuntimeError("not ready"), None]
        ) as run:
            with self.assertRaises(RuntimeError):
                switch.apply("new", "new IDs", "old", "old IDs", "snapshot")
            self.assertEqual(
                run.call_args_list,
                [
                    call("new", "new IDs", "snapshot"),
                    call("old", "old IDs", "snapshot"),
                ],
            )

    def test_unexpected_overlay(self):
        with self.assertRaises(SystemExit):
            switch.render(
                {switch.HOST: b"unexpected", switch.BACKUP: b""},
                {k: k for k in isolated.APPS},
            )

    @unittest.skipUnless(OLD.is_dir(), "requires the original Windows owner archive")
    def test_installed_archive_round_trip(self):
        release = OLD / "copilot-release-lite-23.tar.gz"
        config = update.baseline(release)
        self.assertEqual(set(config), set(update.FILES))
        with tarfile.open(release, "r:gz") as source:
            orig = {
                m.name.removeprefix("./"): source.extractfile(m).read()
                for m in source
                if m.name.removeprefix("./") in (switch.HOST, switch.BACKUP)
            }
        aliases = {
            name: name.split(":")[0] + ":prefs-" + update.BASE
            for name in isolated.NAMES
        }
        revised = switch.render(orig, aliases)
        self.assertIn(b"source: /run/copilot-metrics", revised[switch.HOST])
        self.assertIn(aliases[isolated.APPS[1]].encode(), revised[switch.HOST])
        self.assertEqual(
            revised[switch.BACKUP].replace(
                aliases[isolated.APPS[0]].encode(), isolated.APPS[0].encode()
            ),
            orig[switch.BACKUP],
        )
        meta = json.loads((OLD / "copilot-release-lite-23.manifest.json").read_text())
        self.assertEqual(meta["commit"], update.BASE)
        tar = OLD / "copilot-images-lite-23.tar"
        images = archive_images(
            tar, meta["images"], tar.with_suffix(".tar.sha256").read_text().split()[0]
        )
        with tempfile.TemporaryDirectory(dir=OLD.parent) as tmp:
            copy = Path(tmp) / "renamed.tar"
            isolated.rewrite(tar, copy, aliases)
            import hashlib

            with copy.open("rb") as stream:
                checksum = hashlib.file_digest(stream, "sha256").hexdigest()
            expected = {aliases[k]: v for k, v in meta["images"].items()}
            self.assertEqual(
                archive_images(copy, expected, checksum),
                {aliases[k]: v for k, v in images.items()},
            )
            with self.assertRaises(SystemExit):
                archive_images(copy, meta["images"], checksum)

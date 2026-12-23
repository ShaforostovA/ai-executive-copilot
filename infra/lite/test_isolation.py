"""Fixture-only tests for archive naming, template guards and scoped cleanup."""

import io
import json
import shutil
import subprocess as sp
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import isolated as iso
import scope

HERE = Path(__file__).parent.resolve()
REPO = HERE.parent.parent
PROJECT = "closedcheck" + "a" * 24


class Isolation(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=HERE)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.build = iso.tags(PROJECT, "build")
        self.load = iso.tags(PROJECT, "load")

    def archive(self, oci):
        source = self.root / "source.tar"
        names = [*self.build.values(), *iso.BASE]
        tables = {
            "manifest.json": [{"RepoTags": [n], "Config": "config"} for n in names]
        }
        if oci:
            tables["index.json"] = {
                "manifests": [
                    {
                        "digest": "sha256:example",
                        "annotations": {
                            "io.containerd.image.name": iso.qualified(n),
                            "org.opencontainers.image.ref.name": n.split(":")[1],
                        },
                    }
                    for n in names
                ]
            }
        else:
            tables["repositories"] = {
                n.split(":")[0]: {n.split(":")[1]: "abc"} for n in names
            }
        with tarfile.open(source, "w") as archive:
            for name, data in [
                *((key, json.dumps(value).encode()) for key, value in tables.items()),
                ("blobs/sha256/" + "a" * 64, b"unchanged"),
            ]:
                info = tarfile.TarInfo(name)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        release = self.root / "release.tar"
        local = self.root / "local.tar"
        iso.rewrite(source, release, dict(zip(names, iso.NAMES, strict=True)))
        iso.rewrite(release, local, self.load)
        for path, expected in [(release, iso.NAMES), (local, self.load.values())]:
            with tarfile.open(path) as archive:
                self.assertEqual(
                    {
                        r["RepoTags"][0]
                        for r in json.load(archive.extractfile("manifest.json"))
                    },
                    set(expected),
                )
                self.assertEqual(
                    archive.extractfile("blobs/sha256/" + "a" * 64).read(), b"unchanged"
                )
                if oci:
                    rows = json.load(archive.extractfile("index.json"))["manifests"]
                    self.assertEqual(
                        {
                            iso.normalize(r["annotations"]["io.containerd.image.name"])
                            for r in rows
                        },
                        set(expected),
                    )
                else:
                    rows = json.load(archive.extractfile("repositories"))
                    self.assertEqual(
                        {k + ":" + v for k, items in rows.items() for v in items},
                        set(expected),
                    )

    def test_classic(self):
        self.archive(False)

    def test_oci(self):
        self.archive(True)

    def test_unexpected_and_missing_tags(self):
        for names in [iso.NAMES[:-1], (*iso.NAMES, "unrelated:latest")]:
            with self.assertRaises(RuntimeError):
                iso.metadata("manifest.json", [{"RepoTags": list(names)}], self.load)

    def test_script_templates(self):
        build = iso.build_script(REPO, self.root, PROJECT)
        loader = iso.loader_script(REPO / "infra/lite/offline_load.sh", self.root)
        for script in (build, loader, HERE / "linux-tests.sh"):
            sp.run(
                [
                    Path(shutil.which("git")).parent.parent / "bin/bash.exe",
                    "-n",
                    script.as_posix(),
                ],
                check=True,
            )
        for tag in self.build.values():
            self.assertIn(tag, build.read_text())
        self.assertIn("import_private(Path(archive)", loader.read_text())
        self.assertNotIn('"docker", "load"', loader.read_text())
        compile(
            loader.read_text().split("<<'PY'\n")[1].split("\nPY\n")[0], "loader", "exec"
        )

    def test_collision(self):
        with (
            patch("scope.sp.check_output", return_value=PROJECT + "-existing"),
            self.assertRaises(RuntimeError),
        ):
            scope.project_free(PROJECT)

    def test_cleanup_on_failure(self):
        existing = {
            "servicedesk-lite:latest": "sha256:other",
            iso.APPS[0]: "sha256:old",
        }
        first = next(iter(self.build.values()))
        (self.root / "0.id").write_text("sha256:ours")
        with (
            patch("scope.project_free"),
            patch(
                "scope.inventory",
                side_effect=[existing, {**existing, first: "sha256:ours"}, existing],
            ),
            patch("scope.sp.run") as run,
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "interrupted"),
                scope.managed(PROJECT, self.root),
            ):
                raise RuntimeError("interrupted")
            run.assert_called_once_with(
                ["docker", "image", "rm", "--no-prune", first], check=True
            )

    def test_changed_tag_is_never_removed(self):
        changed = {next(iter(self.build.values())): "sha256:other"}
        (self.root / "0.id").write_text("sha256:ours")
        with (
            patch("scope.project_free"),
            patch("scope.inventory", side_effect=[{}, changed, changed]),
            patch("scope.sp.run") as run,
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "left behind"),
                scope.managed(PROJECT, self.root),
            ):
                pass
            run.assert_not_called()

    def test_cannot_reuse_private_tag(self):
        collision = {next(iter(self.build.values())): "sha256:occupied"}
        with (
            patch("scope.project_free"),
            patch("scope.inventory", return_value=collision),
            patch("scope.sp.run") as run,
        ):
            with (
                self.assertRaisesRegex(RuntimeError, "collision"),
                scope.managed(PROJECT, self.root),
            ):
                self.fail("Build began with a conflicting tag")
            run.assert_not_called()

    def test_build_lock(self):
        with (
            scope.lock(self.root),
            self.assertRaisesRegex(RuntimeError, "Another Build"),
            scope.lock(self.root),
        ):
            self.fail("Parallel owner build opened the same output")

    def test_import_only_sees_private_names(self):
        self.archive(True)

        def verify(command, check):
            self.assertTrue(check)
            self.assertEqual(command[:3], ["docker", "load", "-i"])
            with tarfile.open(command[3]) as package:
                meta = json.load(package.extractfile("manifest.json"))
                self.assertEqual(
                    {r["RepoTags"][0] for r in meta}, set(self.load.values())
                )

        with (
            patch.dict("os.environ", {"RUN_DIR": str(self.root)}),
            patch(
                "isolated.inventory", return_value=dict.fromkeys(iso.NAMES, "occupied")
            ),
            patch("isolated.sp.run", side_effect=verify) as run,
        ):
            iso.import_private(
                self.root / "release.tar", PROJECT, dict.fromkeys(iso.NAMES)
            )
            run.assert_called_once()

    def test_busy_engine_is_allowed(self):
        with patch(
            "scope.sp.check_output",
            side_effect=[
                "postgres\nservicedesk-lite\nqdrant",
                "",
                "data",
                "",
                "internal",
                "",
            ],
        ):
            scope.project_free(PROJECT)


if __name__ == "__main__":
    unittest.main()

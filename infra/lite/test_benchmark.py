"""Protocol tests with local Python children. No Docker or external accounts."""

import io
import json
import sys
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock, patch

import bench_watch as watch
import closed
import load_test

COMMAND = [sys.executable, "-u", "-"]


def result():
    return {
        **load_test.summary([12] * 1500),
        "stage": "complete",
        "duration_seconds": 1800,
        "remaining": 0,
        "users": 5,
        "per_user": [300] * 5,
        "single_ms": [10, 11, 12],
        "free_mib": 3072,
        "errors": 0,
        "mock_sync": True,
        "failure": "none",
    }


class Benchmark(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "trace"
        self.trace = watch.Trace(self.folder, "abc", 1800)

    def test_diagnostic_cannot_issue_pass(self):
        with (
            patch.object(sys, "stdout", new_callable=io.StringIO),
            patch.object(closed, "source"),
            patch.object(closed.scan, "scan"),
            patch.dict(closed.os.environ, {"DOCKER_HOST": ""}),
            patch.object(
                closed,
                "get",
                side_effect=[
                    "desktop-linux",
                    "npipe:////./pipe/dockerDesktopLinuxEngine",
                    "linux/amd64",
                ],
            ),
            patch.object(closed.scope, "lock", return_value=nullcontext()),
            patch.object(closed.scope, "managed", return_value=nullcontext({})),
            patch.object(closed, "out", self.folder),
            patch.object(closed, "package") as package,
        ):
            closed.build(diagnostic=True)
        self.assertTrue(package.call_args.kwargs["diagnostic"])
        self.assertFalse((self.folder / "PASS").exists())

    def test_gate(self):
        data = result()
        self.assertTrue(watch.accepted(data, 1800))
        for change in (
            {"duration_seconds": 120},
            {"errors": 1},
            {"free_mib": 3071},
            {"users": 4},
            {"p95_ms": 3001},
            {"mock_sync": False},
            {"per_user": [0, 600, 300, 300, 300]},
            {"requests": 1499, "per_user": [299, 300, 300, 300, 300]},
        ):
            self.assertFalse(watch.accepted(data | change, 1800))
        self.assertTrue(watch.accepted(data | {"duration_seconds": 120}, 120))

    def test_stream(self):
        raw = json.dumps(result() | {"unexpected": "sensitive"})
        child = f"""import sys
print("timeout sensitive",file=sys.stderr)
print("PROGRESS " + {raw!r})
print("REPORT " + {raw!r})
"""
        self.assertEqual(
            watch.supervise(COMMAND, child.encode(), self.trace, 10), result()
        )
        self.assertEqual(self.trace.signals["timeout"], 1)
        for file in self.folder.iterdir():
            self.assertNotIn("sensitive", file.read_text())
        self.assertIn("PROGRESS", (self.folder / "events.jsonl").read_text())

    def test_bad_event(self):
        for field in ({"p99_ms": float("nan")}, {"stage": "unknown"}, {"users": 6}):
            with self.assertRaises(watch.Stopped):
                watch.parse_event(b"REPORT " + json.dumps(result() | field).encode())

    def test_deadlines(self):
        for timeout, watchdog, label in (
            (4, 0.35, "no_progress"),
            (0.35, 4, "total_timeout"),
        ):
            with self.assertRaisesRegex(watch.Stopped, label):
                watch.supervise(
                    COMMAND,
                    b"import time; time.sleep(8)",
                    self.trace,
                    timeout,
                    watchdog,
                )

    def test_suspend(self):
        with patch.object(watch, "time") as clock:
            clock.monotonic.side_effect = [0, 1]
            clock.time.side_effect = [0, 310]
            with self.assertRaisesRegex(watch.Stopped, "host_gap"):
                watch.supervise(COMMAND, b"pass", self.trace, 400)
        self.assertEqual(
            json.loads((self.folder / "last.json").read_text())["gap_seconds"], 310
        )

    def test_sleep_guard(self):
        state = Mock(return_value=0x80000000)
        with (
            patch.object(watch, "os", name="nt") as system,
            patch.object(watch.ctypes, "windll", create=True) as api,
        ):
            system.name = "nt"
            api.kernel32.SetThreadExecutionState = state
            with self.assertRaises(ValueError), watch.keep_awake():
                raise ValueError
            self.assertEqual(
                [x.args[0] for x in state.call_args_list], [0x80000001, 0x80000000]
            )

    def test_samples(self):
        self.trace.ids = {"postgres": "own"}
        responses = [
            b"running false 0 0 healthy",
            b"1048576\n2097152\nusage_usec 2000000\nthrottled_usec 30\noom 0\noom_kill 0\n",
            b"5|1|0|22",
        ]
        self.trace.previous = {"postgres": (0, 0)}
        with (
            patch.object(watch, "docker", side_effect=responses),
            patch.object(watch.sp, "check_output", return_value=b"sensitive deadlock"),
            patch.object(watch.time, "monotonic", return_value=10),
        ):
            self.trace.snapshot(failed=True, reason="no_progress")
        raw = (self.folder / "last.json").read_text()
        self.assertNotIn("sensitive", raw)
        row = json.loads(raw)["containers"]["postgres"]
        self.assertEqual(row["database"]["lock_waiters"], 1)
        self.assertEqual(row["log_counts"]["lock"], 1)
        self.assertEqual((row["ram_mib"], row["cpu_pct"]), (1, 20))

    def test_restart(self):
        self.trace.ids = {"api": "own"}
        with (
            patch.object(watch, "docker", return_value=b"exited true 1 137 none"),
            self.assertRaisesRegex(watch.Stopped, "container_failure"),
        ):
            self.trace.snapshot()

    def test_http_status_failure(self):
        class Site:
            def __init__(self, *args):
                self.n = 0

            def request(self, route, body=None, **kwargs):
                if route.endswith("/login"):
                    return json.dumps({"user_id": body["id"]})
                if route.endswith("/dashboard"):
                    self.n += 1
                    if self.n > 3:
                        raise SystemExit("sensitive")
                return "{}"

        async def synced(*_):
            pass

        rows = [{"id": i} for i in range(5)]
        with (
            patch.object(load_test, "sync_probe", synced),
            patch.object(sys, "stdout", new_callable=io.StringIO) as stream,
            self.assertRaises(SystemExit),
        ):
            load_test.benchmark(Site, "test", rows, 120)
        output = stream.getvalue()
        self.assertNotIn("sensitive", output)
        kind, data = watch.parse_event(output.splitlines()[-1].encode())
        self.assertEqual((kind, data["failure"]), ("FAILED", "dashboard"))

    def test_exit_without_report(self):
        with self.assertRaisesRegex(watch.Stopped, "exec_incomplete"):
            watch.supervise(COMMAND, b"pass", self.trace, 5)


if __name__ == "__main__":
    unittest.main()

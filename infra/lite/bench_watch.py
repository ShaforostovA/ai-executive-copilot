"""Host-side supervision for the disposable LITE load test. Never record raw output."""

import ctypes
import json
import math
import os
import queue
import re
import subprocess as sp
import threading
import time
from contextlib import contextmanager
from datetime import UTC, datetime

SERVICES = ("api", "frontend", "postgres", "caddy")
STAGES = {
    "login",
    "permissions",
    "single",
    "sync",
    "mail_connect",
    "mail_sync",
    "calendar_connect",
    "calendar_verify",
    "calendar_select",
    "calendar_sync",
    "maintenance",
    "load",
    "complete",
}
ERRORS = {
    "none",
    "http_timeout",
    "dashboard",
    "sync_timeout",
    "sync",
    "clock_gap",
    "user_stalled",
    "incomplete",
    "setup",
}
METRICS = (
    "duration_seconds",
    "remaining",
    "requests",
    "errors",
    "p50_ms",
    "p95_ms",
    "p99_ms",
    "max_ms",
    "free_mib",
    "users",
)
SIGNALS = {
    "timeout": b"timeout|timed out",
    "lock": b"deadlock|lock wait",
    "pool": b"queuepool|too many clients|connection slots",
    "memory": b"out of memory|oomkill|memoryerror",
    "disconnect": b"broken pipe|reset by peer|unexpected eof|closed pipe",
    "http5xx": rb"HTTP/[12][.0-9]*[\" ]+5[0-9]{2}",
    "error": b"error|exception|fatal|panic",
}


class Stopped(RuntimeError):
    """Only fixed, non-sensitive failure labels."""


def parse_event(line):
    kind, _, raw = line.partition(b" ")
    if kind not in (b"PROGRESS", b"STEP", b"REPORT", b"FAILED"):
        return None
    try:
        data = json.loads(raw)
        if (
            data["stage"] not in STAGES
            or data["failure"] not in ERRORS
            or type(data["mock_sync"]) is not bool
        ):
            raise ValueError
        fields = {k: data[k] for k in METRICS}
        per_user = data["per_user"]
        single = data["single_ms"]
        if (
            not isinstance(per_user, list)
            or len(per_user) != 5
            or not isinstance(single, list)
            or len(single) > 3
        ):
            raise ValueError
        for v in [*fields.values(), *per_user, *single]:
            if (
                type(v) not in (int, float)
                or not math.isfinite(v)
                or not 0 <= v <= 10**12
            ):
                raise ValueError
        if sum(per_user) != data["requests"] or data["users"] != 5:
            raise ValueError
        return kind.decode(), {
            **fields,
            **{
                k: data[k]
                for k in ("stage", "failure", "per_user", "single_ms", "mock_sync")
            },
        }
    except (ValueError, TypeError, KeyError, OverflowError):
        raise Stopped("invalid_event") from None


def accepted(report, seconds):
    return (
        seconds in (120, 1800)
        and report["stage"] == "complete"
        and report["duration_seconds"] >= seconds
        and report["users"] == 5
        and len(report["per_user"]) == 5
        and min(report["per_user"]) > 0
        and sum(report["per_user"])
        == report["requests"]
        >= math.ceil(seconds * 1500 / 1800)
        and len(report["single_ms"]) == 3
        and report["mock_sync"] is True
        and report["errors"] == 0
        and report["failure"] == "none"
        and report["p95_ms"] <= 3000
        and report["free_mib"] >= 3072
    )


def signals(raw):
    return {
        k: len(re.findall(pattern, raw, re.IGNORECASE))
        for k, pattern in SIGNALS.items()
    }


def docker(*args):
    return sp.check_output(["docker", *args], stderr=sp.DEVNULL, timeout=5)


def resource_sample(ids, previous, logs=False):
    """IDs resolved from this Compose project only. Never inspect environment or SQL text."""
    result = {}
    for service, cid in ids.items():
        row = result[service] = {}
        try:
            state, oom, restart, exit_code, health = (
                docker(
                    "inspect",
                    "--format",
                    "{{.State.Status}} {{.State.OOMKilled}} {{.RestartCount}} {{.State.ExitCode}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}",
                    cid,
                )
                .decode()
                .split()
            )
            if state not in {
                "running",
                "created",
                "exited",
                "dead",
                "paused",
                "restarting",
                "removing",
            } or health not in {"healthy", "starting", "unhealthy", "none"}:
                raise ValueError
            row.update(
                status=state,
                health=health,
                oom=oom == "true",
                restarts=int(restart),
                exit_code=int(exit_code),
            )
            if state == "running":
                raw = docker(
                    "exec",
                    cid,
                    "cat",
                    "/sys/fs/cgroup/memory.current",
                    "/sys/fs/cgroup/memory.peak",
                    "/sys/fs/cgroup/cpu.stat",
                    "/sys/fs/cgroup/memory.events",
                ).splitlines()
                stat = {line.split()[0]: int(line.split()[1]) for line in raw[2:]}
                now = time.monotonic()
                cpu = stat[b"usage_usec"]
                row.update(
                    ram_mib=round(int(raw[0]) / 1048576, 1),
                    peak_mib=round(int(raw[1]) / 1048576, 1),
                    oom_events=stat[b"oom"],
                    oom_kills=stat[b"oom_kill"],
                    throttled_usec=stat[b"throttled_usec"],
                )
                if service in previous:
                    then, used = previous[service]
                    row["cpu_pct"] = round(
                        (cpu - used) / max(0.001, now - then) / 10000, 2
                    )
                previous[service] = (now, cpu)
        except (OSError, sp.SubprocessError, ValueError, KeyError, IndexError):
            row["sample_error"] = True
        if logs:
            try:
                tail = sp.check_output(
                    ["docker", "logs", "--tail", "150", cid],
                    stderr=sp.STDOUT,
                    timeout=5,
                )
                row["log_counts"] = signals(tail)
            except (OSError, sp.SubprocessError):
                row["log_unavailable"] = True
    if "postgres" in ids:
        try:
            sql = """select count(*), count(*) filter(where wait_event_type='Lock'),
              count(*) filter(where state='idle in transaction'),current_setting('max_connections')::int
              from pg_stat_activity where datname=current_database() and pid<>pg_backend_pid()"""
            values = docker(
                "exec",
                ids["postgres"],
                "psql",
                "-XAt",
                "-U",
                "closed",
                "-d",
                "closed",
                "-c",
                sql,
            )
            result["postgres"]["database"] = dict(
                zip(
                    (
                        "connections",
                        "lock_waiters",
                        "idle_in_transaction",
                        "max_connections",
                    ),
                    map(int, values.split(b"|")),
                    strict=True,
                )
            )
        except (OSError, sp.SubprocessError, ValueError):
            result["postgres"]["sql_unavailable"] = True
    return result


class Trace:
    def __init__(self, folder, sha, seconds):
        folder.mkdir(parents=True, exist_ok=False)
        self.folder = folder
        self.sha = sha
        self.seconds = seconds
        self.ids = {}
        self.previous = {}
        self.last = {}
        self.stage = "startup"
        self.signals = signals(b"")
        print("Benchmark diagnostics:", folder, flush=True)

    def save(self, event, **details):
        record = {
            "at": datetime.now(UTC).isoformat(),
            "commit": self.sha,
            "target_seconds": self.seconds,
            "event": event,
            "stage": self.stage,
            "metrics": self.last,
            **details,
        }
        encoded = json.dumps(record, allow_nan=False) + "\n"
        with (self.folder / "events.jsonl").open("a", encoding="utf-8") as f:
            f.write(encoded)
        tmp = self.folder / "last.tmp"
        tmp.write_text(encoded, encoding="utf-8")
        tmp.replace(self.folder / "last.json")

    def snapshot(self, failed=False, reason=None):
        rows = resource_sample(self.ids, self.previous, logs=failed)
        self.save(
            "diagnostics" if failed else "sample",
            containers=rows,
            output_counts=self.signals,
            reason=reason,
        )
        if failed:
            return
        msg = []
        for name, row in rows.items():
            msg.append(
                f"{name}={row.get('status', '?')}/{row.get('health', '?')} RAM={row.get('ram_mib', '?')}MiB CPU={row.get('cpu_pct', '-')}% restart={row.get('restarts', '?')} OOM={row.get('oom', '?')}"
            )
        print(" | ".join(msg), flush=True)
        for row in rows.values():
            if (
                row.get("oom")
                or row.get("oom_events")
                or row.get("oom_kills")
                or row.get("restarts")
                or row.get("status", "running") != "running"
            ):
                raise Stopped("container_failure")


@contextmanager
def keep_awake():
    if os.name != "nt":
        yield
        return
    set_state = ctypes.windll.kernel32.SetThreadExecutionState
    set_state.argtypes = [ctypes.c_uint32]
    set_state.restype = ctypes.c_uint32
    previous = set_state(
        0x80000001
    )  # ES_CONTINUOUS | ES_SYSTEM_REQUIRED, current thread only
    if not previous:
        raise Stopped("sleep_guard_unavailable")
    try:
        yield
    finally:
        if not set_state(previous | 0x80000000):
            raise Stopped("sleep_guard_restore_failed")


def supervise(command, source, trace, timeout, watchdog=100):
    """One bounded writer, a continuously draining reader and a progress deadline."""
    events = queue.Queue(maxsize=256)
    start = last = prior = time.monotonic()
    prior_wall = time.time()
    process = sp.Popen(command, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT)

    def feed():
        try:
            with process.stdin as pipe:
                pipe.write(source)
        except OSError:
            events.put(b"stdin_failed")

    def drain():
        try:
            with process.stdout as stream:
                while line := stream.readline(16384):
                    events.put(line)
        finally:
            events.put(None)

    writer = threading.Thread(target=feed, daemon=True)
    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    writer.start()
    report = None
    last_count = -1
    steps = set()
    try:
        while True:
            now = time.monotonic()
            wall = time.time()
            gap = max(now - prior, wall - prior_wall)
            if gap > 60:
                trace.save("host_gap", gap_seconds=round(gap, 2))
                raise Stopped("host_gap")
            prior, prior_wall = now, wall
            if now - start >= timeout:
                raise Stopped("total_timeout")
            if now - last >= watchdog:
                raise Stopped("no_progress")
            try:
                line = events.get(timeout=min(1, watchdog / 2, timeout / 2))
            except queue.Empty:
                continue
            if line is None:
                break
            if line == b"stdin_failed":
                raise Stopped("stdin_failed")
            parsed = parse_event(line)
            if not parsed:
                for key, count in signals(line).items():
                    trace.signals[key] += count
                continue
            kind, data = parsed
            trace.stage = data["stage"]
            trace.last = data
            trace.save(kind, host_seconds=round(now - start, 2))
            if kind == "FAILED" or data["errors"]:
                raise Stopped("guest_failed")
            if (kind == "STEP" and trace.stage not in steps) or data[
                "requests"
            ] > last_count:
                steps.add(trace.stage)
                last = time.monotonic()
                last_count = data["requests"]
            if kind in ("PROGRESS", "REPORT"):
                print(
                    f"LITE {data['stage']} elapsed={data['duration_seconds']:.0f}s remaining={data['remaining']}s requests={data['requests']} errors={data['errors']} p50/p95/p99={data['p50_ms']}/{data['p95_ms']}/{data['p99_ms']}ms",
                    flush=True,
                )
                trace.snapshot()
            if kind == "REPORT":
                report = data
        try:
            code = process.wait(timeout=10)
        except sp.TimeoutExpired:
            raise Stopped("exec_exit_timeout") from None
        writer.join(timeout=1)
        if code or report is None or writer.is_alive():
            raise Stopped("exec_incomplete")
        return report
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)
        reader.join(timeout=1)
        writer.join(timeout=1)

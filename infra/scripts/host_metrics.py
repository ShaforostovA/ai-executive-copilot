"""Linux host only. Write an allow-listed snapshot into a dedicated read-only bind."""

import json
import os
import shutil
import time
from pathlib import Path


def read(path):
    return Path(path).read_text().splitlines()


def counters():
    fields = list(map(int, read("/proc/stat")[0].split()[1:9]))
    return sum(fields), sum(fields[3:5])


def sample(previous, history, until):
    total, idle = counters()
    span = total - previous[0]
    if span <= 0:
        raise ValueError("No CPU interval")
    cpu = round(100 * (1 - (idle - previous[1]) / span), 1)
    history = (history + [cpu])[-12:]
    mem = {
        row.split(":")[0]: int(row.split()[1]) // 1024 for row in read("/proc/meminfo")
    }
    disk = shutil.disk_usage("/var/lib/docker")
    now = int(time.time())
    mean = round(sum(history) / len(history), 1)
    if mean >= 90 or cpu >= 99:
        until = now + 90
    if until > 0 and mean > 75:
        until = max(until, now + 15)
    return (
        (total, idle),
        history,
        until,
        {
            "timestamp": now,
            "cpus": os.cpu_count(),
            "cpu": cpu,
            "average": mean,
            "peak": max(history),
            "history": history,
            "memory": mem["MemTotal"],
            "available": mem["MemAvailable"],
            "swap": mem["SwapTotal"],
            "swap_free": mem["SwapFree"],
            "disk": disk.total // 1048576,
            "disk_free": disk.free // 1048576,
            "paused_until": until,
        },
    )


def main():
    directory = Path("/run/copilot-metrics")
    previous, history, until = counters(), [], 0
    while True:
        time.sleep(5)
        previous, history, until, data = sample(previous, history, until)
        tmp = directory / "next"
        tmp.write_text(json.dumps(data))
        tmp.chmod(0o644)
        tmp.replace(directory / "metrics.json")


if __name__ == "__main__":
    main()

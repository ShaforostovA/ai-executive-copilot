"""One-shot root-side application update. Only run from verified private staging."""

import hashlib
import json
import os
import re
import shutil
import subprocess as sp
import tempfile
import time
from pathlib import Path

from image_chain import require, verify_loaded

ROOT = Path("/opt/copilot-closed")
ETC = Path("/etc/copilot-closed")
BACKUPS = Path("/var/backups/copilot-closed")
HOST = "infra/compose.lite-host.yml"
BACKUP = "infra/lite/backup.sh"
STACK = [
    "docker",
    "compose",
    "--env-file",
    str(ETC / "closed.env"),
    "-p",
    "copilot-lite",
]
for part in ("prod", "closed", "lite", "lite-host"):
    STACK.extend(["-f", "infra/compose." + part + ".yml"])


def digest(data):
    return hashlib.sha256(data).hexdigest()


def render(original, aliases):
    api = aliases["copilot-api:lite-23"]
    frontend = aliases["copilot-frontend:lite-23"]
    host = original[HOST].decode().replace("\r\n", "\n")
    backup = original[BACKUP].decode()
    require(
        host.count("  api:\n") == 1 and backup.count("copilot-api:lite-23") == 1,
        "Unexpected installed layout",
    )
    host = host.replace(
        "  api:\n", f"  frontend:\n    image: {frontend}\n  api:\n    image: {api}\n"
    )
    return {
        HOST: host.encode(),
        BACKUP: backup.replace("copilot-api:lite-23", api).encode(),
    }


def command(*args):
    return sp.check_output(args, cwd=ROOT, text=True).strip()


def stack(*args):
    return command(*STACK, *args)


def atomic(name, content):
    path = ROOT / name
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(content)
        os.fchmod(tmp.fileno(), path.stat().st_mode & 0o777)
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, path)


def guard():
    # Keep expanded secrets in the pipe, never print the Compose document.
    sp.run(
        ["python3", "guard.py"],
        input=stack("config", "--format", "json"),
        text=True,
        check=True,
    )


def state(ids):
    guard()
    for service, (ref, identities) in ids.items():
        cid = stack("ps", "-q", service)
        require(
            re.fullmatch("[0-9a-f]{64}", cid), "Expected a single running " + service
        )
        ref_used, image, running = command(
            "docker",
            "inspect",
            "-f",
            "{{.Config.Image}} {{.Image}} {{.State.Running}}",
            cid,
        ).split()
        require(
            ref_used == ref and image in identities and running == "true",
            "Unexpected running image: " + service,
        )
    require(
        stack("port", "caddy", "443") == "127.0.0.1:8443", "Unexpected HTTPS binding"
    )
    command("python3", str(ETC / "sessions.py"), "health")
    result = stack(
        "exec",
        "-T",
        "postgres",
        "psql",
        "-XAt",
        "-U",
        "closed",
        "-d",
        "closed",
        "-c",
        "select version_num from alembic_version; select count(*) from users;",
    ).splitlines()
    require(
        len(result) == 2 and result[0] == "lite_20261223_01" and int(result[1]) > 0,
        "Check users and schema",
    )
    return (
        stack("ps", "-q", "postgres"),
        stack("ps", "-q", "caddy"),
        result,
        digest((ETC / "closed.env").read_bytes()),
        digest((ETC / "root.crt").read_bytes()),
    )


def switch(files, ids, snapshot):
    for name, data in files.items():
        atomic(name, data)
    guard()
    stack(
        "up",
        "-d",
        "--no-deps",
        "--no-build",
        "--pull",
        "never",
        "--wait",
        "--wait-timeout",
        "240",
        "api",
        "frontend",
    )
    require(state(ids) == snapshot, "Unexpected change to persistent installation")


def apply(files, ids, previous, old_ids, snapshot):
    try:
        switch(files, ids, snapshot)
    except BaseException:
        print("Switch failed. Restoring previous application pair.", flush=True)
        switch(previous, old_ids, snapshot)
        print("PREVIOUS_PAIR_RESTORED", flush=True)
        raise


def main():
    import fcntl

    os.umask(0o077)
    plan = json.loads(Path("plan.json").read_text())
    require(
        os.getuid() == 0 and os.environ.get("SSH_CONNECTION", "").endswith(" 22"),
        "Expected SSH root",
    )
    require(
        not any(k.startswith(("DOCKER_", "COMPOSE_")) for k in os.environ)
        and command(
            "docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"
        )
        == "unix:///var/run/docker.sock",
        "Expected local Docker",
    )
    require(digest((ETC / "root.crt").read_bytes()) == plan["pin"], "CA changed")
    sample = json.loads(Path("/run/copilot-metrics/metrics.json").read_text())
    require(
        0 <= time.time() - sample["timestamp"] <= 30
        and sample["available"] >= 384
        and sample["paused_until"] <= time.time(),
        "Insufficient runtime headroom",
    )
    for unit in ["copilot-lite", "copilot-metrics", "copilot-closed-backup.timer"]:
        command("systemctl", "is-active", "--quiet", unit)
    lock = (BACKUPS / ".lock").open("a")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    stamp = plan["backup"]
    require(re.fullmatch("[0-9]{8}T[0-9]{6}Z", stamp), "Invalid backup")
    backup = BACKUPS / stamp
    require(
        (backup / "VERIFIED").read_text().strip() == stamp
        and 0 <= time.time() - (backup / "VERIFIED").stat().st_mtime < 3600,
        "Fresh verified backup required",
    )
    sp.run(["sha256sum", "--quiet", "-c", "SHA256SUMS"], cwd=backup, check=True)
    original = {key: Path(key).name for key in [HOST, BACKUP]}
    original = {k: Path(v).read_bytes() for k, v in original.items()}
    revised = render(original, plan["aliases"])
    undo = plan["undo"]
    current, target = (revised, original) if undo else (original, revised)
    for name, expected in plan["files"].items():
        path = ROOT / name
        require(
            not path.is_symlink()
            and digest(original[name] if name in original else path.read_bytes())
            == expected,
            "Original configuration mismatch: " + name,
        )
        if name in current:
            require(
                path.read_bytes() == current[name], "Installed file changed: " + name
            )
    verify_loaded(plan["before"], {k: k for k in plan["before"]})
    old = {
        key.split(":")[0].removeprefix("copilot-"): (key, v[:2])
        for key, v in plan["before"].items()
    }
    if not undo:
        snapshot = state(old)
        existing = set(
            command(
                "docker", "image", "ls", "-a", "--format", "{{.Repository}}:{{.Tag}}"
            ).splitlines()
        )
        aliases = set(plan["aliases"].values())
        require(
            not existing.intersection(aliases) or aliases <= existing,
            "Partial update tags. Inspect before reusing.",
        )
        require(
            shutil.disk_usage("/var/lib/docker").free > 4608 * 1048576,
            "Insufficient disk reserve",
        )
        if not aliases <= existing:
            command("docker", "load", "-i", str(Path("images.tar").resolve()))
    verify_loaded(plan["after"], plan["aliases"])
    new = old.copy()
    for service in ("api", "frontend"):
        name = f"copilot-{service}:lite-23"
        new[service] = (plan["aliases"][name], plan["after"][name][:2])
    if undo:
        snapshot = state(new)
    require(
        shutil.disk_usage("/var/lib/docker").free > 3072 * 1048576,
        "Insufficient free space",
    )
    apply(target, old if undo else new, current, new if undo else old, snapshot)
    print("PREFERENCES_REVERTED" if undo else "PREFERENCES_UPDATED", plan["commit"])


if __name__ == "__main__":
    main()

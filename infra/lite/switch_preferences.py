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


def read_overlay(revised, image):
    # Reallocate a bounded slice of the existing API budget. Never add public ports.
    header = f"""  yandex-gate:
    image: {image}
    pull_policy: never
    user: "10001:10001"
    command: ["python","-IBS","/app/backend/scripts/yandex_gate.py"]
    read_only: true
    cap_drop: [ALL]
    security_opt: ["no-new-privileges:true"]
    networks: [default,yandex-egress]
    restart: "on-failure:3"
    mem_limit: 32m
    memswap_limit: 32m
    cpus: 0.03
    pids_limit: 12
    logging:
      driver: local
      options: {{max-size: "2m", max-file: "2"}}
    healthcheck:
      test: ["CMD","python","-IBS","-c","import socket; socket.create_connection(('127.0.0.1',8443),2).close()"]
      interval: 30s
      timeout: 5s
      retries: 3
  api:
    mem_limit: 352m
    memswap_limit: 352m
    cpus: 0.35
    environment:
      COPILOT_YANDEX_RELAY: "1"
      COPILOT_YANDEX_IMAP_HOST: imap.yandex.com
      COPILOT_YANDEX_IMAP_PORT: "993"
      COPILOT_YANDEX_ALLOWED_FOLDERS: INBOX
      COPILOT_CALENDAR_CALDAV_BASE_URL: https://caldav.yandex.ru
      COPILOT_YANDEX_AUTO_SYNC_ENABLED: "true"
      COPILOT_CALENDAR_AUTO_SYNC_ENABLED: "true"
"""
    host = revised[HOST].decode().replace("  api:\n", header)
    return {
        **revised,
        HOST: (host + "\nnetworks:\n  yandex-egress:\n    driver: bridge\n").encode(),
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


def guard(ids):
    # Keep expanded secrets in the pipe, never print the Compose document.
    sp.run(
        ["python3", "guard.py"] + (["--yandex-read"] if "yandex-gate" in ids else []),
        input=stack("config", "--format", "json"),
        text=True,
        check=True,
    )


def state(ids):
    guard(ids)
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
    if "yandex-gate" not in ids and b"  yandex-gate:" in (ROOT / HOST).read_bytes():
        stack("stop", "yandex-gate")
    for name, data in files.items():
        atomic(name, data)
    guard(ids)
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
        *(["yandex-gate"] if "yandex-gate" in ids else []),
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
    mode = plan["action"]
    current, target = (revised, original) if undo else (original, revised)
    relay = read_overlay(revised, plan["aliases"]["copilot-api:lite-23"])
    if mode == "EnableYandexRead":
        current, target = revised, relay
    elif mode == "DisableYandexRead":
        current, target = relay, revised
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
    if mode == "UpdatePreferences":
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
    if mode in {"EnableYandexRead", "DisableYandexRead"}:
        prepared = {**new, "yandex-gate": new["api"]}
        previous, following = (
            (new, prepared) if mode == "EnableYandexRead" else (prepared, new)
        )
        snapshot = state(previous)
        if mode == "EnableYandexRead":
            require(
                stack(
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
                    "select count(*) from system_policy where config->'enabled' ?| array['mail_auto','calendar_auto']",
                )
                == "0",
                "Disable scheduled sync before preparing the relay",
            )
        apply(target, following, current, previous, snapshot)
        print(mode + "_OK", plan["commit"])
        return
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

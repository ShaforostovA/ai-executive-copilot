"""Private localhost production stack. Docker output may include env values; never echo it."""

import argparse
import base64
import getpass
import hashlib
import json
import os
import re
import secrets
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".local-live"
FILE = STATE / ".env"
PROJECT = "copilot-live-" + hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def initialize():
    STATE.mkdir(mode=0o700, exist_ok=True)
    require(not FILE.exists(), "Existing configuration preserved.")
    with os.fdopen(
        os.open(FILE, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w"
    ) as file:
        file.write(f"""POSTGRES_USER=copilot_live
POSTGRES_DB=copilot_live
POSTGRES_PASSWORD={secrets.token_hex(32)}
CREDENTIAL_ENCRYPTION_KEY={base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()}
DOMAIN=localhost:8443
ACME_EMAIL=local@example.invalid
GIGACHAT_ENABLED=false
GIGACHAT_CREDENTIALS=
AI_DAILY_LIMIT=1
PILOT_OAUTH=0
PILOT_COMPLETIONS=0
PILOT_EMBEDDINGS=0
TELEGRAM_TRANSPORT=disabled
TELEGRAM_BOT_USERNAME=
TELEGRAM_BOT_TOKEN=
YANDEX_ALLOWED_FOLDERS=INBOX
MAIL_SYNC=false
CALENDAR_SYNC=false
CALENDAR_WRITE=false
FULL=false
GIGACHAT_EMBEDDING_DIMENSION=
WHISPER_MODEL_DIR=
""")
    print("Created private .local-live/.env. Back it up securely before use.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["init", "check", "start", "user", "stop"])
    action = parser.parse_args().action
    if action == "init":
        initialize()
        return
    require(FILE.is_file(), "Run init first or restore your original private file.")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("COMPOSE_", "COPILOT_"))
    }
    values = {}
    for line in FILE.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        require(
            sep
            and re.fullmatch("[A-Z_]+", key)
            and key not in values
            and not any(c in value for c in "$#'\""),
            "Invalid or duplicate setting.",
        )
        values[key] = value.strip()
    require(
        not any(
            k.startswith(("COMPOSE_", "COPILOT_", "DOCKER_"))
            or k in ("APP_VERSION", "TRANSCRIPTION_PROVIDER")
            for k in values
        ),
        "Unsupported override.",
    )
    # Ignore inherited developer settings. Only our private file supplies Compose substitutions.
    for path in (ROOT / "infra").glob("compose.*yml"):
        for key in re.findall(r"\$\{([A-Z_]+)", path.read_text(encoding="utf8")):
            env.pop(key, None)
    env["APP_VERSION"] = PROJECT
    args = ["docker", "compose", "--env-file", str(FILE), "-p", PROJECT]

    def compose(*command):
        result = subprocess.run(
            [*args, *command], env=env, cwd=ROOT, check=False, capture_output=True
        )
        require(
            not result.returncode,
            "Compose failed at "
            + command[0]
            + ". Check Docker, ports, private settings and local image dependencies.",
        )
        return result.stdout

    def overlay(name):
        args.extend(["-f", str(ROOT / "infra" / ("compose." + name + ".yml"))])

    overlay("prod")
    overlay("telegram")
    if values.get("TELEGRAM_TRANSPORT") == "live":
        args.extend(["--profile", "telegram"])
    if action == "stop":
        # Match the fixed project even if optional modules have since been disabled.
        overlay("transcription")
        args.extend(["--profile", "*"])
        overlay("local-live")
        running = subprocess.run(
            [
                "docker",
                "ps",
                "-q",
                "--filter",
                "label=com.docker.compose.project=" + PROJECT,
            ],
            capture_output=True,
            check=True,
            env=env,
        )
        if running.stdout.strip():
            subprocess.run(
                ["docker", "stop", *running.stdout.decode().split()],
                check=True,
                env=env,
                capture_output=True,
            )
        print("Stopped. Data preserved.")
        return
    for name in (
        "MAIL_SYNC",
        "CALENDAR_SYNC",
        "CALENDAR_WRITE",
        "GIGACHAT_ENABLED",
        "FULL",
    ):
        require(values.get(name) in ("true", "false"), "Invalid " + name)
    require(
        values.get("DOMAIN") == "localhost:8443"
        and re.fullmatch("[a-f0-9]{64}", values.get("POSTGRES_PASSWORD", ""))
        and re.fullmatch(
            "[A-Za-z0-9_-]{43}=", values.get("CREDENTIAL_ENCRYPTION_KEY", "")
        ),
        "Restore the generated domain and database/encryption settings.",
    )
    ai = values["GIGACHAT_ENABLED"] == "true"
    require(
        not ai or values.get("GIGACHAT_CREDENTIALS"), "Missing GigaChat credentials."
    )
    require(
        values.get("TELEGRAM_TRANSPORT") == "disabled"
        or (
            values.get("TELEGRAM_TRANSPORT") == "live"
            and values.get("TELEGRAM_BOT_USERNAME")
            and values.get("TELEGRAM_BOT_TOKEN")
        ),
        "Check Telegram settings.",
    )
    for key in ("PILOT_OAUTH", "PILOT_COMPLETIONS", "PILOT_EMBEDDINGS"):
        require(values.get(key, "0").isdigit(), "Invalid " + key)
    full = values["FULL"] == "true"
    if full:
        require(
            ai
            and values.get("GIGACHAT_EMBEDDING_DIMENSION", "").isdigit()
            and int(values["GIGACHAT_EMBEDDING_DIMENSION"]) > 0,
            "Verify GigaChat and dimension.",
        )
        model = Path(values.get("WHISPER_MODEL_DIR", ""))
        require(
            model.is_absolute()
            and all(
                (model / f).is_file()
                for f in ("model.bin", "config.json", "tokenizer.json")
            ),
            "Check local Whisper model.",
        )
        overlay("transcription")
        overlay("full")
        overlay("local-budget-worker")
        args.extend(["--profile", "transcription"])
    overlay("local-live")
    config = json.loads(compose("config", "--format", "json"))
    services = config["services"]
    for service in services.values():
        settings = service.get("environment", {})
        if "COPILOT_DATABASE_URL" in settings:
            require(
                settings["COPILOT_ENVIRONMENT"] == "production"
                and settings.get("COPILOT_USE_DEMO_REPOSITORY", "false") == "false"
                and not any(
                    v == "mock" or ("MOCK" in k and v == "true")
                    for k, v in settings.items()
                ),
                "Unsafe provider configuration.",
            )
    if full:
        require(
            int(services["transcription-worker"]["mem_limit"]) >= 2624 * 1024 * 1024,
            "Whisper small needs at least 2624 MiB including the safety reserve.",
        )
        for name in ("api", "transcription-worker"):
            require(
                any(
                    v.get("source") == "meeting_audio"
                    for v in services[name]["volumes"]
                )
                and services[name]["environment"]["COPILOT_TRANSCRIPTION_PROVIDER"]
                == "faster_whisper",
                "Verify shared audio mount and provider.",
            )
    print("Compose configuration OK:", PROJECT, ", ".join(sorted(services)))
    if action == "check":
        return
    if action == "user":
        require(
            input("Create or reset a local LIVE account? Type LIVE: ") == "LIVE",
            "Cancelled.",
        )
        email = input("Email: ").strip()
        password = getpass.getpass("Password (12+): ")
        require(
            "@" in email
            and len(password.strip()) >= 12
            and password == getpass.getpass("Repeat: "),
            "Invalid email or password.",
        )
        env.update(
            COPILOT_ADMIN_EMAIL=email,
            COPILOT_ADMIN_PASSWORD=password,
            COPILOT_ADMIN_ORGANIZATION_SLUG="local-live",
            COPILOT_ADMIN_ORGANIZATION_NAME="Local",
        )
        compose(
            "exec",
            "-T",
            *(
                part
                for k in env
                if k.startswith("COPILOT_ADMIN_")
                for part in ("-e", k)
            ),
            "api",
            "python",
            "backend/scripts/create_initial_user.py",
        )
        print("Account ready.")
        return
    print("Building application images...", flush=True)
    compose("build", "api", "frontend")
    if full:
        require(
            not subprocess.run(
                [
                    "docker",
                    "build",
                    "-f",
                    "backend/Dockerfile.transcription-worker",
                    "--build-arg",
                    "BASE_IMAGE=copilot-api:" + PROJECT,
                    "-t",
                    "copilot-transcription-worker:" + PROJECT,
                    ".",
                ],
                cwd=ROOT,
                check=False,
                env=env,
                capture_output=True,
            ).returncode,
            "Worker base build failed.",
        )
        compose("build", "transcription-worker")
    compose("up", "-d", "--no-build", "--wait", "--wait-timeout", "200")
    compose(
        "cp",
        "caddy:/data/caddy/pki/authorities/local/root.crt",
        str(STATE / "local-ca.crt"),
    )
    print(
        "Review .local-live/local-ca.crt and trust in a dedicated browser profile. https://localhost:8443"
    )


if __name__ == "__main__":
    main()

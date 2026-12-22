"""Private localhost production stack. Docker output may include env values; never echo it."""

import argparse
import base64
import getpass
import hashlib
import ipaddress
import json
import os
import re
import secrets
import ssl
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STATE = ROOT / ".local-live"
FILE = STATE / ".env"
PROJECT = "copilot-live-" + hashlib.sha256(str(ROOT).encode()).hexdigest()[:10]


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def validate_providers(services):
    for name, service in services.items():
        settings = service.get("environment", {})
        if (
            name in ("api", "telegram", "transcription-worker", "migrate")
            or "COPILOT_DATABASE_URL" in settings
        ):
            require(
                settings.get("COPILOT_ENVIRONMENT") == "production"
                and settings.get("COPILOT_USE_DEMO_REPOSITORY", "false") == "false"
                and not any(
                    str(v).lower() == "mock"
                    or ("MOCK" in k and str(v).lower() not in ("false", "0"))
                    for k, v in settings.items()
                ),
                "Unsafe provider configuration.",
            )


def validate_ai(values):
    require(
        values.get("GIGACHAT_SCOPE", "GIGACHAT_API_PERS")
        in {"GIGACHAT_API_PERS", "GIGACHAT_API_B2B", "GIGACHAT_API_CORP"},
        "Check GIGACHAT_SCOPE against the API project.",
    )
    bundle = values.get("GIGACHAT_CA_BUNDLE")
    if bundle:
        path = Path(bundle)
        require(
            path.is_absolute() and path.is_file(),
            "Check absolute GIGACHAT_CA_BUNDLE path.",
        )
        try:
            require(
                b"PRIVATE KEY" not in path.read_bytes(),
                "Use public CA certificates only.",
            )
            ssl.create_default_context(cafile=str(path))
        except (ValueError, OSError):
            raise SystemExit(
                "Invalid GIGACHAT_CA_BUNDLE. Use a trusted PEM certificate chain."
            ) from None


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
LIVE_SUBNET=172.31.246.0/24
ACME_EMAIL=local@example.invalid
GIGACHAT_ENABLED=false
GIGACHAT_CREDENTIALS=
GIGACHAT_SCOPE=GIGACHAT_API_PERS
GIGACHAT_CA_BUNDLE=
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
LOCAL_SPEECH=false
GIGACHAT_EMBEDDING_DIMENSION=
WHISPER_MODEL_DIR=
WHISPER_BEAM_SIZE=1
WHISPER_VAD_FILTER=true
""")
    print("Created private .local-live/.env. Back it up securely before use.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action", choices=["init", "check", "start", "user", "stop", "usage"]
    )
    parser.add_argument("--rate", action="append", default=[])
    parser.add_argument("--owner")
    parser.add_argument("--start")
    parser.add_argument("--end")
    cli = parser.parse_args()
    action = cli.action
    if action != "usage" and (cli.rate or cli.owner or cli.start or cli.end):
        parser.error("Report options require usage.")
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
    if action == "usage":
        overlay("local-live")
        flags = ["--rate=" + value for value in cli.rate]
        for field in ("owner", "start", "end"):
            if value := getattr(cli, field):
                flags.append(f"--{field}={value}")
        print(
            compose(
                "exec", "-T", "api", "python", "backend/scripts/ai_usage.py", *flags
            )
            .decode()
            .strip()
        )
        return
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
    try:
        subnet = ipaddress.IPv4Network(values.get("LIVE_SUBNET", "172.31.246.0/24"))
    except ValueError:
        raise SystemExit("Invalid LIVE_SUBNET.") from None
    require(
        subnet.prefixlen == 24
        and any(
            subnet.subnet_of(ipaddress.IPv4Network(block))
            for block in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")
        ),
        "LIVE_SUBNET must be a private IPv4 /24.",
    )
    ai = values["GIGACHAT_ENABLED"] == "true"
    validate_ai(values)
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
    daily = values.get("AI_DAILY_LIMIT", "1")
    require(
        daily.isdecimal() and 1 <= int(daily) <= 10000,
        "Invalid AI_DAILY_LIMIT (1..10000)",
    )
    for key in ("PILOT_OAUTH", "PILOT_COMPLETIONS", "PILOT_EMBEDDINGS"):
        require(values.get(key, "0").isdecimal(), "Invalid " + key)
        if ai and not int(values.get(key, "0")):
            print(f"{key}=0 blocks this operation. Verify approved limits before use.")
    full = values["FULL"] == "true"
    require(
        values.get("LOCAL_SPEECH", "false") in ("true", "false"), "Invalid LOCAL_SPEECH"
    )
    speech = full or values.get("LOCAL_SPEECH") == "true"
    require(
        not full or values.get("LOCAL_SPEECH") != "true", "Choose FULL or LOCAL_SPEECH."
    )
    if full:
        require(
            ai
            and values.get("GIGACHAT_EMBEDDING_DIMENSION", "").isdigit()
            and int(values["GIGACHAT_EMBEDDING_DIMENSION"]) > 0,
            "Verify GigaChat and dimension.",
        )
    if speech:
        require(
            values.get("WHISPER_BEAM_SIZE", "1") in {str(n) for n in range(1, 11)}
            and values.get("WHISPER_VAD_FILTER", "true") in ("true", "false"),
            "Use WHISPER_BEAM_SIZE=1..10 and WHISPER_VAD_FILTER=true or false.",
        )
        model = Path(values.get("WHISPER_MODEL_DIR", ""))
        require(
            model.is_absolute()
            and all(
                (model / f).is_file()
                for f in (
                    "model.bin",
                    "config.json",
                    "tokenizer.json",
                    "vocabulary.txt",
                )
            ),
            "Check local Whisper model.",
        )
        overlay("transcription")
        overlay("full" if full else "local-speech")
        if full:
            overlay("local-budget-worker")
        args.extend(["--profile", "transcription"])
    overlay("local-live")
    if ai and values.get("GIGACHAT_CA_BUNDLE"):
        overlay("local-ca")
        if full:
            overlay("local-ca-worker")
    config = json.loads(compose("config", "--format", "json"))
    services = config["services"]
    validate_providers(services)
    if speech:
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
    # Compose up leaves previously enabled profiles running after a downgrade.
    for service in ("telegram", "transcription-worker", "qdrant"):
        if service not in services:
            ids = (
                subprocess.run(
                    [
                        "docker",
                        "ps",
                        "-q",
                        "--filter",
                        "label=com.docker.compose.project=" + PROJECT,
                        "--filter",
                        "label=com.docker.compose.service=" + service,
                    ],
                    capture_output=True,
                    check=True,
                    env=env,
                )
                .stdout.decode()
                .split()
            )
            if ids:
                subprocess.run(
                    ["docker", "stop", *ids], capture_output=True, check=True, env=env
                )
    print("Building application images...", flush=True)
    compose("build", "api", "frontend")
    if speech:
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

import json
import sys


def require(ok):
    if not ok:
        raise SystemExit("Unsafe or unexpected closed configuration")


require(sys.argv[1:] in ([], ["--yandex-read"]))
reading = sys.argv[1:] == ["--yandex-read"]
config = json.load(sys.stdin)
services = config["services"]
require(
    set(services)
    == {"api", "postgres", "frontend", "migrate", "budget-init", "caddy"}
    | ({"yandex-gate"} if reading else set())
)
require(config["networks"]["default"]["internal"] is True)
for name, svc in services.items():
    require("build" not in svc and svc.get("pull_policy") == "never")
    require(
        not svc.get("privileged") and not svc.get("cap_add") and not svc.get("devices")
    )
    for mount in svc.get("volumes", []):
        if mount["type"] == "bind":
            require(
                mount.get("read_only")
                and (
                    name == "api"
                    and mount["source"] == "/run/copilot-metrics"
                    and mount["target"] == "/run/copilot"
                    or name == "caddy"
                    and mount["target"] == "/etc/caddy/Caddyfile"
                    and "docker.sock" not in mount["source"]
                )
            )
    if name == "yandex-gate":
        require(
            reading
            and svc["image"] == services["api"]["image"]
            and not svc.get("ports")
            and not svc.get("volumes")
            and not svc.get("environment")
        )
        require(
            set(svc["networks"]) == {"default", "yandex-egress"}
            and config["networks"]["yandex-egress"]["driver"] == "bridge"
        )
        require(
            svc["command"] == ["python", "-IBS", "/app/backend/scripts/yandex_gate.py"]
            and not svc.get("entrypoint")
        )
        require(
            svc["read_only"]
            and svc["cap_drop"] == ["ALL"]
            and svc["user"] == "10001:10001"
        )
        require(
            int(svc["mem_limit"]) == 32 * 1048576
            and float(svc["cpus"]) == 0.03
            and svc["pids_limit"] == 12
        )
        require(
            not any(
                svc.get(k)
                for k in (
                    "network_mode",
                    "pid",
                    "ipc",
                    "secrets",
                    "configs",
                    "extra_hosts",
                    "dns",
                )
            )
        )
    elif name != "caddy":
        require(not svc.get("ports") and set(svc.get("networks", {})) <= {"default"})
    if name in ("api", "migrate"):
        e = svc["environment"]
        prepared = reading and name == "api"
        require(
            e["COPILOT_YANDEX_IMAP_HOST"]
            == ("imap.yandex.com" if prepared else "127.0.0.1")
        )
        require(
            e["COPILOT_CALENDAR_CALDAV_BASE_URL"]
            == ("https://caldav.yandex.ru" if prepared else "https://127.0.0.1")
        )
        require(e.get("COPILOT_YANDEX_RELAY") == ("1" if prepared else None))
        if prepared:
            require(
                e["COPILOT_YANDEX_IMAP_PORT"] == "993"
                and e["COPILOT_YANDEX_ALLOWED_FOLDERS"] == "INBOX"
            )
            require(
                e["COPILOT_YANDEX_AUTO_SYNC_MAX_CONCURRENT"]
                == e["COPILOT_CALENDAR_AUTO_SYNC_MAX_CONCURRENT"]
                == "1"
            )
        for key in ("YANDEX_AUTO_SYNC_ENABLED", "CALENDAR_AUTO_SYNC_ENABLED"):
            require(e["COPILOT_" + key] == ("true" if prepared else "false"))
        require(e["COPILOT_DEPLOYMENT_PROFILE"] == "lite")
        require(
            e["COPILOT_ENVIRONMENT"] == "production"
            and e["COPILOT_SESSION_COOKIE_SECURE"] == "true"
        )
        require(
            not e.get("COPILOT_GIGACHAT_CREDENTIALS")
            and e["COPILOT_TELEGRAM_TRANSPORT"] == "disabled"
        )
        require(
            e["COPILOT_TRANSCRIPTION_PROVIDER"] == "disabled"
            and e["COPILOT_TRANSCRIPTION_MINUTES_EXTRACTOR"] == "none"
        )
        for k in (
            "GIGACHAT_ENABLED",
            "CALENDAR_WRITE_ENABLED",
            "SEMANTIC_ENABLED",
            "ASSISTANT_ENABLED",
            "USE_DEMO_REPOSITORY",
        ):
            require(e["COPILOT_" + k] == "false")
        for k in ("OAUTH", "EMBEDDINGS", "COMPLETIONS"):
            require(e["COPILOT_PILOT_" + k] == "0")
        require(e["COPILOT_AI_USAGE_DIR"] == "/var/lib/copilot/budget/usage")
require(
    any(
        v["source"] == "pilot_budget" and v["target"] == "/var/lib/copilot/budget"
        for v in services["api"]["volumes"]
    )
)
p = services["caddy"]["ports"]
require(
    len(p) == 1
    and p[0]["host_ip"] == "127.0.0.1"
    and str(p[0]["published"]) == "8443"
    and str(p[0]["target"]) == "443"
)
require(sum(int(v["mem_limit"]) for v in services.values()) <= 1088 * 1048576)
require(sum(float(v["cpus"]) for v in services.values()) <= 0.9)
require(all(v["memswap_limit"] == v["mem_limit"] for v in services.values()))
require(services["api"]["environment"]["COPILOT_DEPLOYMENT_PROFILE"] == "lite")
print("LITE_CONFIG_OK")

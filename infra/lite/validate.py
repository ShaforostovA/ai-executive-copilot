import json
import subprocess
import sys
import tempfile
from pathlib import Path

import closed as c

c.source()
raw = c.run


class End(Exception):
    pass


def limited(*a, **kw):
    if a[0] == "docker" and "config" not in a:
        if "up" in a:
            raise End
        if "down" in a:
            return
        raise RuntimeError("No deployment in validation")
    if a[0] == sys.executable:
        for failure in (
            "public port",
            "swap",
            "CPU",
            "credentials",
            "socket",
            "memory",
            "calendar write",
        ):
            cfg = json.loads(kw["input"])
            api = cfg["services"]["api"]
            if failure == "public port":
                cfg["services"]["caddy"]["ports"][0]["host_ip"] = "0.0.0.0"
            elif failure == "swap":
                api["memswap_limit"] = 2**30
            elif failure == "CPU":
                api["cpus"] = 1
            elif failure == "credentials":
                api["environment"]["COPILOT_GIGACHAT_CREDENTIALS"] = "test"
            elif failure == "socket":
                api["volumes"].append(
                    {
                        "type": "bind",
                        "source": "/var/run/docker.sock",
                        "target": "/var/run/docker.sock",
                        "read_only": True,
                    }
                )
            elif failure == "memory":
                api["mem_limit"] = api["memswap_limit"] = 2**30
            elif failure == "calendar write":
                api["environment"]["COPILOT_CALENDAR_WRITE_ENABLED"] = "true"
            if (
                subprocess.run(
                    a,
                    check=False,
                    input=json.dumps(cfg).encode(),
                    stderr=subprocess.PIPE,
                ).returncode
                == 0
            ):
                raise RuntimeError("Unsafe configuration accepted: " + failure)
            print("Rejected " + failure)
    return raw(*a, **kw)


c.run = limited
with tempfile.TemporaryDirectory(dir=c.here) as t:
    try:
        c.blank_stack(Path(t))
    except End:
        print("Isolated Compose configuration verified")
    else:
        raise SystemExit(1)
for name in ["closed.py", "sessions.py", "guard.py", "local-smoke.py", "validate.py"]:
    compile((c.here / name).read_text(), name, "exec")
print("Syntax OK")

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
        cfg = json.loads(kw["input"])
        cfg["services"]["caddy"]["ports"][0]["host_ip"] = "0.0.0.0"
        assert (
            subprocess.run(
                a, check=False, input=json.dumps(cfg).encode(), stderr=subprocess.PIPE
            ).returncode
            != 0
        )
        print("Rejected public port")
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

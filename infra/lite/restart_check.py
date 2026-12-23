"""Only after local-smoke.py has established the isolated localhost mapping."""

import json
import tempfile
from pathlib import Path


def verify_restart(site, ca, credentials):
    with tempfile.NamedTemporaryFile("w") as pem:
        pem.write(ca + "\n")
        pem.flush()
        client = site("https://localhost:8443", Path(pem.name))
    client.request("/api/v1/auth/login", credentials)
    state = json.loads(client.request("/api/v1/settings"))
    if state["preferences"]["step"] != 3 or state["role"] != "system":
        raise RuntimeError("Settings lost on restart")
    print("LITE_LOAD_AND_RESTART_OK")

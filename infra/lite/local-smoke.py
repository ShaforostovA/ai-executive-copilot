# Runs only in the private disposable Compose network, inside the API container.
import json
import socket
import tempfile
from pathlib import Path


def smoke(ca, credentials, site, ensure):
    lookup = socket.getaddrinfo
    socket.getaddrinfo = lambda host, port, *args, **kw: lookup(
        "caddy" if host == "localhost" else host,
        443 if host == "localhost" else port,
        *args,
        **kw,
    )
    with tempfile.NamedTemporaryFile("w", suffix=".crt") as pem:
        pem.write(ca + "\n")
        pem.flush()
        client1, client2 = (
            site("https://localhost:8443", Path(pem.name)) for _ in range(2)
        )
    client1.ready()
    for i, c in enumerate([client1, client2]):
        c.request("/api/v1/auth/me", code=401)
        c.request("/api/v1/auth/login", credentials[i])
        dashboard = json.loads(c.request("/api/v1/dashboard"))
        ensure(
            not dashboard["attention_items"] and dashboard["data_origin"] == "LIVE",
            "Not empty",
        )
        ensure(
            json.loads(c.request("/api/v1/auth/me"))["email"]
            == credentials[i]["email"],
            "Isolation failed",
        )
    client1.request("/api/v1/auth/logout", {}, code=204)
    client1.request("/api/v1/auth/me", code=401)
    client2.request("/api/v1/auth/me")
    client2.request("/api/v1/auth/logout", {}, code=204)
    print("OFFLINE_SMOKE_OK")

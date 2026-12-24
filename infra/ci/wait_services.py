"""Readiness for the two disposable GitLab services. Never print URLs or responses."""

import socket
import time
from http.client import HTTPConnection, HTTPException


def probe(host, port, timeout):
    connection = HTTPConnection(host, port, timeout=timeout)
    phase = "tcp"
    try:
        # Connect directly to the job service alias, ignoring HTTP proxy settings.
        connection.connect()
        if host == "postgres":
            return "ready"
        phase = "http"
        connection.request("GET", "/readyz")
        with connection.getresponse() as response:
            return (
                "ready" if response.status == 200 else f"http status={response.status}"
            )
    except socket.gaierror as exc:
        return f"dns errno={exc.errno}"
    except TimeoutError:
        return f"{phase} timeout"
    except OSError as exc:
        return f"{phase} errno={exc.errno}"
    except HTTPException:
        return "http protocol error"
    finally:
        connection.close()


def wait(host, port, seconds=90):
    start = time.monotonic()
    deadline = start + seconds
    previous = None
    attempt = 0
    while (remaining := deadline - time.monotonic()) > 0:
        attempt += 1
        status = probe(host, port, min(3, remaining))
        if status != previous or attempt % 10 == 0:
            elapsed = time.monotonic() - start
            print(
                f"{host}:{port} attempt={attempt} elapsed={elapsed:.1f}s {status}",
                flush=True,
            )
        if status == "ready":
            return
        previous = status
        time.sleep(max(0, min(1, deadline - time.monotonic())))
    raise SystemExit(
        f"Disposable service {host}:{port} failed readiness after {seconds}s ({previous})"
    )


if __name__ == "__main__":
    wait("postgres", 5432)
    wait("qdrant", 6333)

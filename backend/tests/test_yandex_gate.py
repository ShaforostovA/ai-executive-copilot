import importlib.util
import socket
import threading
from pathlib import Path
from unittest.mock import Mock

import pytest

from copilot_api.infrastructure.yandex_imap import _RelayedIMAP

spec = importlib.util.spec_from_file_location(
    "gate", Path(__file__).parents[1] / "scripts/yandex_gate.py"
)
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


def test_relay_denies_non_public_target(monkeypatch):
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a: [(None, ("127.0.0.1", 443))])
    monkeypatch.setattr(socket, "create_connection", lambda *a, **kw: pytest.fail("Private target"))
    with pytest.raises(OSError):
        gate.connect_public("caldav.yandex.ru", 443)


@pytest.mark.parametrize(
    "request_line",
    [
        b"CONNECT other.example:443 HTTP/1.1",
        b"CONNECT caldav.yandex.ru:80 HTTP/1.1",
        b"PUT / HTTP/1.1",
    ],
)
def test_gate_rejects_other_destinations(monkeypatch, request_line):
    monkeypatch.setattr(gate, "connect_public", lambda *a: pytest.fail("External request"))
    client, server = socket.socketpair()
    with client, server:
        client.settimeout(1)
        client.sendall(request_line + b"\r\n\r\n")
        gate.Relay(server, None, Mock(server_address=("localhost", 8443)))
        assert b"403" in client.recv(128)


@pytest.mark.parametrize("port", [8443, 1993])
def test_gate_passes_only_configured_target(monkeypatch, port):
    client, server = socket.socketpair()
    out, provider = socket.socketpair()
    connect = Mock(return_value=out)
    monkeypatch.setattr(gate, "connect_public", connect)
    with provider, client, server:
        provider.settimeout(2)
        client.settimeout(2)
        worker = threading.Thread(
            target=gate.Relay,
            args=(server, None, Mock(server_address=("localhost", port))),
            daemon=True,
        )
        worker.start()
        if port == 8443:
            client.sendall(
                b"CONNECT caldav.yandex.ru:443 HTTP/1.1\r\nHost: caldav.yandex.ru:443\r\n\r\n"
            )
            assert b"200" in client.recv(128)
        client.sendall(b"binary\x00")
        assert provider.recv(128) == b"binary\x00"
        provider.sendall(b"ok")
        assert client.recv(128) == b"ok"
        connect.assert_called_once_with(*gate.DESTINATIONS[port])
        client.shutdown(socket.SHUT_WR)
        worker.join(2)
        assert not worker.is_alive()


def test_imap_relay_preserves_provider_hostname(monkeypatch):
    transport = Mock()
    monkeypatch.setattr(socket, "create_connection", transport)
    client = object.__new__(_RelayedIMAP)
    client.host = "imap.yandex.com"
    client.port = 993
    client.ssl_context = Mock()
    client._create_socket(20)
    transport.assert_called_once_with(("yandex-gate", 1993), timeout=20)
    client.ssl_context.wrap_socket.assert_called_once_with(
        transport.return_value, server_hostname="imap.yandex.com"
    )

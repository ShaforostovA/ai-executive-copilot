"""Only loopback listeners and simulated network failures, never application data."""

import io
import socket
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

import wait_services as services


class Readiness(unittest.TestCase):
    def test_postgres_tcp_only(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen()
            with patch(
                "socket.getaddrinfo",
                return_value=socket.getaddrinfo(
                    *listener.getsockname(), type=socket.SOCK_STREAM
                ),
            ):
                self.assertEqual(services.probe("postgres", 5432, 1), "ready")

    def test_qdrant_not_ready_then_ready(self):
        paths = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                paths.append(self.path)
                self.send_response_only(503 if len(paths) == 1 else 200)
                self.end_headers()
                self.wfile.write(b"private diagnostic body")

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            output = io.StringIO()
            try:
                with redirect_stdout(output):
                    services.wait(*server.server_address, seconds=5)
            finally:
                server.shutdown()
                thread.join(2)
        self.assertEqual(paths, ["/readyz", "/readyz"])
        self.assertIn("http status=503", output.getvalue())
        self.assertIn("ready", output.getvalue())
        self.assertNotIn("private", output.getvalue())

    def test_connection_errors(self):
        for error, expected in (
            (socket.gaierror(-2, "private"), "dns errno=-2"),
            (ConnectionRefusedError(111, "private"), "tcp errno=111"),
            (TimeoutError("private"), "tcp timeout"),
        ):
            with (
                self.subTest(expected=expected),
                patch("socket.create_connection", side_effect=error),
            ):
                self.assertEqual(services.probe("qdrant", 6333, 1), expected)

    def test_http_timeout(self):
        with (
            patch.object(services.HTTPConnection, "connect"),
            patch.object(services.HTTPConnection, "request", side_effect=TimeoutError),
        ):
            self.assertEqual(services.probe("qdrant", 6333, 1), "http timeout")

    def test_unavailable_fails_closed(self):
        with (
            patch.object(services, "probe", return_value="http status=503"),
            self.assertRaisesRegex(SystemExit, "http status=503"),
        ):
            services.wait("qdrant", 6333, seconds=0.1)


if __name__ == "__main__":
    unittest.main()

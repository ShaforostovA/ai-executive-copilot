"""LITE byte relay. No passwords, no TLS termination, no user-selected destinations."""

import ipaddress
import select
import socket
import socketserver
import threading
import time

# A separate fixed TCP listener for IMAPS and a single exact CONNECT for CalDAV.
DESTINATIONS = {1993: ("imap.yandex.com", 993), 8443: ("caldav.yandex.ru", 443)}
SLOTS = threading.BoundedSemaphore(4)


def connect_public(host, port):
    for *_, address in socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM):
        if ipaddress.ip_address(address[0]).is_global:
            try:
                return socket.create_connection(address, timeout=10)
            except OSError:
                continue
    raise OSError("Unreachable")


class Relay(socketserver.BaseRequestHandler):
    def handle(self):
        client = self.request
        client.settimeout(8)
        port = self.server.server_address[1]
        try:
            if port == 8443:
                header = bytearray()
                while not header.endswith(b"\r\n\r\n"):
                    block = client.recv(1024)
                    if not block or len(header) + len(block) > 4096:
                        return
                    header.extend(block)
                if header.split(b"\r\n", 1)[0] != b"CONNECT caldav.yandex.ru:443 HTTP/1.1":
                    client.sendall(b"HTTP/1.1 403 Forbidden\r\n\r\n")
                    return
            with connect_public(*DESTINATIONS[port]) as upstream:
                if port == 8443:
                    client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                deadline = time.monotonic() + 300
                while time.monotonic() < deadline:
                    ready, _, _ = select.select([client, upstream], [], [], 40)
                    if not ready:
                        break
                    for src in ready:
                        block = src.recv(32768)
                        if not block:
                            return
                        (upstream if src is client else client).sendall(block)
        except OSError:
            return


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = True
    allow_reuse_address = True

    def process_request(self, request, client_address):
        if not SLOTS.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            SLOTS.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            SLOTS.release()


if __name__ == "__main__":
    with Server(("", 1993), Relay) as imap, Server(("", 8443), Relay) as calendar:
        threading.Thread(target=imap.serve_forever, daemon=True).start()
        calendar.serve_forever()

"""Test-only HTTP/CONNECT proxy with an exact synthetic destination allowlist.

This fixture is deliberately not production code and is not an egress security
boundary. It maps synthetic host:port authorities to local test servers so
Chromium's proxy protocol can be exercised without public network traffic.
"""
from __future__ import annotations

import http.client
import select
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


class _ProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, allowed_targets):
        self.allowed_targets = dict(allowed_targets)
        self.observations = []
        self.observations_lock = threading.Lock()
        super().__init__(address, _ProxyHandler)

    def record(self, authority, mode, accepted):
        with self.observations_lock:
            self.observations.append(
                {"authority": authority, "mode": mode, "accepted": accepted}
            )


class _ProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, _format, *args):
        # Keep test output deterministic and avoid logging arbitrary request data.
        return

    def _resolve_test_target(self, authority, mode):
        target = self.server.allowed_targets.get(authority)
        self.server.record(authority, mode, target is not None)
        return target

    def _deny(self):
        body = b"blocked by test proxy"
        self.send_response(403)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_CONNECT(self):
        authority = self.path.lower()
        target = self._resolve_test_target(authority, "CONNECT")
        if target is None:
            self._deny()
            return

        upstream = socket.create_connection(target, timeout=3)
        try:
            self.send_response(200, "Connection Established")
            self.end_headers()
            self.wfile.flush()
            self.connection.setblocking(False)
            upstream.setblocking(False)
            peers = (self.connection, upstream)
            while True:
                readable, _, exceptional = select.select(peers, (), peers, 5)
                if exceptional or not readable:
                    break
                closed = False
                for source in readable:
                    try:
                        data = source.recv(65536)
                    except (BlockingIOError, ConnectionResetError):
                        continue
                    if not data:
                        closed = True
                        break
                    destination = upstream if source is self.connection else self.connection
                    destination.sendall(data)
                if closed:
                    break
        finally:
            upstream.close()
            self.close_connection = True

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.scheme.lower() != "http" or not parsed.hostname:
            self._deny()
            return
        port = parsed.port or 80
        authority = f"{parsed.hostname.lower()}:{port}"
        target = self._resolve_test_target(authority, "HTTP")
        if target is None:
            self._deny()
            return

        upstream = http.client.HTTPConnection(*target, timeout=3)
        try:
            headers = {
                key: value
                for key, value in self.headers.items()
                if key.lower() not in {"proxy-connection", "connection"}
            }
            headers["Connection"] = "close"
            upstream.request(self.command, parsed.path or "/", headers=headers)
            response = upstream.getresponse()
            body = response.read()
            self.send_response(response.status, response.reason)
            for key, value in response.getheaders():
                if key.lower() not in {"connection", "transfer-encoding", "content-length"}:
                    self.send_header(key, value)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        finally:
            upstream.close()
            self.close_connection = True


class LocalConnectProxy:
    """Context-managed test proxy bound only to loopback."""

    def __init__(self, allowed_targets):
        self._server = _ProxyServer(("127.0.0.1", 0), allowed_targets)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="aksi-test-connect-proxy",
            daemon=True,
        )

    @property
    def url(self):
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    @property
    def observations(self):
        with self._server.observations_lock:
            return list(self._server.observations)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)

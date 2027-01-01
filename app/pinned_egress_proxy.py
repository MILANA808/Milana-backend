"""Pinned-IP HTTP/CONNECT egress proxy used by AKSI Chromium sessions.

The proxy resolves A and AAAA records, validates the complete collected answer
set, and dials only the literal IP selected by the pinned TCP connector. HTTPS
is tunneled: Chromium performs TLS and hostname verification end-to-end.
"""
from __future__ import annotations

import ipaddress
import select
import socket
import threading
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from security_poc.egress_contract import (
    build_pinned_connection_plan,
    connected_peer_matches_plan,
)
from security_poc.iana_registry import IanaSpecialPurposeRegistry
from security_poc.pinned_tcp import open_pinned_tcp


@lru_cache(maxsize=1)
def load_default_registry() -> IanaSpecialPurposeRegistry:
    from security_poc.verify_registry_data import verify_registry_data

    verify_registry_data()
    data = Path(__file__).resolve().parents[1] / "security_poc" / "data"
    return IanaSpecialPurposeRegistry.from_csv_snapshots(
        (data / "iana-ipv4-special-registry.csv").read_text(encoding="utf-8"),
        (data / "iana-ipv6-special-registry.csv").read_text(encoding="utf-8"),
    )


def resolve_all_addresses(hostname: str, port: int) -> tuple[str, ...]:
    """Collect A and AAAA answers independently; fail closed on resolver errors."""
    answers: set[str] = set()
    for family in (socket.AF_INET, socket.AF_INET6):
        try:
            rows = socket.getaddrinfo(
                hostname, port, family=family, type=socket.SOCK_STREAM,
            )
        except socket.gaierror as exc:
            if exc.errno == socket.EAI_NONAME:
                continue
            raise OSError("DNS resolver failed") from exc
        for row in rows:
            address = row[4][0]
            ipaddress.ip_address(address)
            answers.add(address)
    if not answers:
        raise OSError("DNS returned no A or AAAA addresses")
    return tuple(sorted(answers))


def _authority(value: str, default_port: int) -> tuple[str, int]:
    if not value or "@" in value:
        raise ValueError("invalid proxy authority")
    parsed = urlsplit("//" + value)
    if not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("invalid proxy authority")
    port = parsed.port or default_port
    if port not in (80, 443):
        raise ValueError("destination port is not allowed")
    host = parsed.hostname.rstrip(".").encode("idna").decode("ascii").lower()
    if not host or "%" in host:
        raise ValueError("invalid destination hostname")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        raise ValueError("IP-literal destinations are not accepted")
    return host, port


def _relay(left: socket.socket, right: socket.socket) -> None:
    peers = (left, right)
    left.setblocking(False)
    right.setblocking(False)
    while True:
        readable, _, exceptional = select.select(peers, (), peers, 30)
        if exceptional or not readable:
            return
        for source in readable:
            try:
                payload = source.recv(65536)
            except (BlockingIOError, ConnectionResetError):
                continue
            if not payload:
                return
            destination = right if source is left else left
            destination.sendall(payload)


class _ProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, registry, deny_networks, resolver):
        self.registry = registry
        self.deny_networks = tuple(deny_networks)
        self.resolver = resolver
        self.observations = []
        self.observations_lock = threading.Lock()
        super().__init__(address, _PinnedProxyHandler)

    def plan(self, host: str, port: int):
        answers = self.resolver(host, port)
        return build_pinned_connection_plan(
            host, port, answers,
            iana_registry=self.registry,
            deny_networks=self.deny_networks,
        )

    def record(self, host, port, plan, actual_peer):
        actual_peer_ip, actual_peer_port = actual_peer[0], actual_peer[1]
        with self.observations_lock:
            self.observations.append({
                "hostname": host,
                "port": port,
                "connect_ip": plan.connect_ip,
                "approved_addresses": list(plan.approved_addresses),
                "actual_peer_ip": actual_peer_ip,
                "actual_peer_port": actual_peer_port,
                "peer_matches_plan": connected_peer_matches_plan(
                    plan, actual_peer_ip,
                ),
            })


class _PinnedProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        return

    def _deny(self, status=403):
        body = b"blocked by pinned egress proxy"
        self.send_response(status)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _connect(self, host, port):
        plan = self.server.plan(host, port)
        upstream = open_pinned_tcp(
            plan,
            iana_registry=self.server.registry,
            deny_networks=self.server.deny_networks,
            timeout=8,
        )
        self.server.record(host, port, plan, upstream.getpeername())
        return upstream

    def do_CONNECT(self):
        upstream = None
        try:
            host, port = _authority(self.path, 443)
            upstream = self._connect(host, port)
            self.send_response(200, "Connection Established")
            self.end_headers()
            self.wfile.flush()
            _relay(self.connection, upstream)
        except Exception:
            if not self.wfile.closed:
                try:
                    self._deny(403)
                except OSError:
                    pass
        finally:
            if upstream is not None:
                upstream.close()
            self.close_connection = True

    def _http_request(self):
        upstream = None
        try:
            parsed = urlsplit(self.path)
            if parsed.scheme.lower() != "http" or not parsed.hostname:
                return self._deny(400)
            host, port = _authority(parsed.netloc, 80)
            upstream = self._connect(host, port)
            target = parsed.path or "/"
            if parsed.query:
                target += "?" + parsed.query
            lines = [f"{self.command} {target} {self.request_version}\r\n"]
            for key, value in self.headers.items():
                if key.lower() not in {"proxy-connection", "connection"}:
                    lines.append(f"{key}: {value}\r\n")
            lines.append("Connection: close\r\n\r\n")
            upstream.sendall("".join(lines).encode("iso-8859-1"))
            transfer = self.headers.get("Transfer-Encoding", "").lower()
            length = self.headers.get("Content-Length")
            if transfer == "chunked":
                while True:
                    line = self.rfile.readline(8192)
                    if not line:
                        raise OSError("incomplete chunked request")
                    upstream.sendall(line)
                    size = int(line.split(b";", 1)[0].strip(), 16)
                    if size == 0:
                        while True:
                            trailer = self.rfile.readline(8192)
                            if not trailer:
                                raise OSError("incomplete chunked trailers")
                            upstream.sendall(trailer)
                            if trailer in (b"\r\n", b"\n"):
                                break
                        break
                    chunk = self.rfile.read(size + 2)
                    if len(chunk) != size + 2:
                        raise OSError("incomplete chunked body")
                    upstream.sendall(chunk)
            elif length is not None:
                remaining = int(length)
                while remaining:
                    chunk = self.rfile.read(min(65536, remaining))
                    if not chunk:
                        raise OSError("incomplete request body")
                    upstream.sendall(chunk)
                    remaining -= len(chunk)
            _relay(self.connection, upstream)
        except Exception:
            if upstream is None:
                try:
                    self._deny(403)
                except OSError:
                    pass
        finally:
            if upstream is not None:
                upstream.close()
            self.close_connection = True

    do_GET = _http_request
    do_POST = _http_request
    do_PUT = _http_request
    do_PATCH = _http_request
    do_DELETE = _http_request
    do_HEAD = _http_request
    do_OPTIONS = _http_request


class PinnedEgressProxy:
    """Loopback-only proxy lifecycle for one Chromium browser process."""

    def __init__(self, *, registry=None, deny_networks=(), resolver=resolve_all_addresses):
        self.registry = registry or load_default_registry()
        self._server = _ProxyServer(
            ("127.0.0.1", 0), self.registry, deny_networks, resolver,
        )
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="aksi-pinned-egress-proxy",
            daemon=True,
        )

    @property
    def url(self) -> str:
        host, port = self._server.server_address
        return f"http://{host}:{port}"

    @property
    def observations(self):
        with self._server.observations_lock:
            return list(self._server.observations)

    def start(self):
        self._thread.start()
        return self

    def close(self):
        self._server.shutdown()
        self._server.server_close()
        if self._thread.is_alive():
            self._thread.join(timeout=3)

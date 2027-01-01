"""Test-only DNS wire server and resolver-pinned HTTP proxy.

Loopback is explicitly permitted only as a synthetic upstream target in this
fixture. This module is not production code and is not an egress boundary.
"""
from __future__ import annotations

import http.client
import ipaddress
import select
import socket
import struct
import threading
from collections import defaultdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit


def _decode_qname(packet: bytes, offset: int) -> tuple[str, int]:
    labels = []
    while True:
        if offset >= len(packet):
            raise ValueError("truncated DNS question")
        size = packet[offset]
        offset += 1
        if size == 0:
            break
        if size & 0xC0:
            raise ValueError("compressed query names are unsupported")
        if size > 63 or offset + size > len(packet):
            raise ValueError("invalid DNS label")
        labels.append(packet[offset:offset + size].decode("ascii").lower())
        offset += size
    return ".".join(labels), offset


def _encode_name(name: str) -> bytes:
    return b"".join(bytes([len(label)]) + label.encode("ascii") for label in name.split(".")) + b"\0"


class ScriptedDnsWireServer:
    """Minimal UDP DNS server returning successive scripted A/AAAA answer sets."""

    def __init__(self, answer_sequences):
        self._sequences = {
            name.lower(): [tuple(values) for values in sequence]
            for name, sequence in answer_sequences.items()
        }
        self._indices = defaultdict(int)
        self._current = {}
        self.queries = []
        self._lock = threading.Lock()
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.settimeout(0.2)
        self.address = self._socket.getsockname()
        self._stopping = threading.Event()
        self._thread = threading.Thread(target=self._serve, daemon=True, name="aksi-test-dns")

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._stopping.set()
        self._thread.join(timeout=2)
        self._socket.close()

    def _answer_values(self, name, qtype):
        with self._lock:
            self.queries.append((name, qtype))
            sequence = self._sequences.get(name)
            if not sequence:
                return ()
            if qtype == 1:
                index = min(self._indices[name], len(sequence) - 1)
                self._current[name] = index
                self._indices[name] += 1
            else:
                index = self._current.get(name, max(0, self._indices[name] - 1))
            if index >= len(sequence):
                return ()
            values = sequence[index]
            return tuple(values[0] if qtype == 1 else values[1])

    def _handle(self, packet):
        if len(packet) < 17:
            return None
        transaction_id = struct.unpack("!H", packet[:2])[0]
        flags = struct.unpack("!H", packet[2:4])[0]
        if flags & 0x8000:
            return None
        qdcount = struct.unpack("!H", packet[4:6])[0]
        if qdcount != 1:
            return None
        name, offset = _decode_qname(packet, 12)
        if offset + 4 > len(packet):
            return None
        qtype, qclass = struct.unpack("!HH", packet[offset:offset + 4])
        question_end = offset + 4
        question = packet[12:question_end]
        if qclass != 1 or qtype not in (1, 28):
            answers = ()
        else:
            answers = self._answer_values(name, qtype)
        records = []
        for value in answers:
            address = ipaddress.ip_address(value)
            if (qtype == 1 and address.version != 4) or (qtype == 28 and address.version != 6):
                continue
            packed = address.packed
            records.append(
                b"\xc0\x0c" + struct.pack("!HHIH", qtype, 1, 0, len(packed)) + packed
            )
        response_flags = 0x8180
        header = struct.pack("!HHHHHH", transaction_id, response_flags, 1, len(records), 0, 0)
        return header + question + b"".join(records)

    def _serve(self):
        while not self._stopping.is_set():
            try:
                packet, peer = self._socket.recvfrom(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                response = self._handle(packet)
                if response:
                    self._socket.sendto(response, peer)
            except (ValueError, UnicodeError, OSError):
                continue


class WireDnsResolver:
    """Queries the test DNS server over UDP for complete A and AAAA sets."""

    def __init__(self, server_address, timeout=1.0):
        self.server_address = server_address
        self.timeout = timeout

    def _query(self, hostname, qtype):
        transaction_id = 0xA51 + qtype
        packet = (
            struct.pack("!HHHHHH", transaction_id, 0x0100, 1, 0, 0, 0)
            + _encode_name(hostname)
            + struct.pack("!HH", qtype, 1)
        )
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as client:
            client.settimeout(self.timeout)
            client.sendto(packet, self.server_address)
            response, _ = client.recvfrom(4096)
        if len(response) < 12:
            raise ValueError("truncated DNS response")
        rid, flags, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", response[:12])
        if rid != transaction_id or not flags & 0x8000 or flags & 0x000F or qdcount != 1:
            raise ValueError("invalid DNS response")
        _, offset = _decode_qname(response, 12)
        offset += 4
        values = []
        for _ in range(ancount):
            if response[offset] & 0xC0 == 0xC0:
                offset += 2
            else:
                _, offset = _decode_qname(response, offset)
            rtype, rclass, _ttl, rdlength = struct.unpack("!HHIH", response[offset:offset + 10])
            offset += 10
            rdata = response[offset:offset + rdlength]
            offset += rdlength
            if rclass == 1 and rtype == qtype:
                if qtype == 1 and rdlength == 4:
                    values.append(str(ipaddress.IPv4Address(rdata)))
                elif qtype == 28 and rdlength == 16:
                    values.append(str(ipaddress.IPv6Address(rdata)))
        return tuple(values)

    def resolve_all(self, hostname):
        return self._query(hostname, 1) + self._query(hostname, 28)


class _DnsProxyServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


class _DnsProxyHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_):
        return

    def _deny(self):
        body = b"blocked by DNS rebinding test proxy"
        self.send_response(403)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        parsed = urlsplit(self.path)
        if parsed.scheme.lower() != "http" or not parsed.hostname:
            self._deny()
            return
        if parsed.hostname.lower() != self.server.hostname or (parsed.port or 80) != 80:
            self._deny()
            return
        try:
            answers = self.server.resolver.resolve_all(parsed.hostname)
            parsed_answers = tuple(str(ipaddress.ip_address(value)) for value in answers)
        except (OSError, ValueError):
            self._deny()
            return
        with self.server.observation_lock:
            self.server.observations.append(parsed_answers)
        # Explicit test-only exception: only this one loopback address may
        # reach the disposable local upstream; all other addresses fail closed.
        if not parsed_answers or any(value not in self.server.allowed_test_ips for value in parsed_answers):
            self._deny()
            return
        pinned_ip = parsed_answers[0]
        upstream = http.client.HTTPConnection(pinned_ip, self.server.upstream_port, timeout=2)
        try:
            headers = {
                key: value for key, value in self.headers.items()
                if key.lower() not in {"proxy-connection", "connection"}
            }
            headers["Connection"] = "close"
            upstream.request("GET", parsed.path or "/", headers=headers)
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


class DnsRebindingTestProxy:
    """Loopback-only HTTP proxy; resolves every request through DNS wire fixture."""

    def __init__(self, *, hostname, upstream_port, resolver, allowed_test_ips=("127.0.0.1",)):
        self._server = _DnsProxyServer(("127.0.0.1", 0), _DnsProxyHandler)
        self._server.hostname = hostname.lower()
        self._server.upstream_port = upstream_port
        self._server.resolver = resolver
        self._server.allowed_test_ips = frozenset(allowed_test_ips)
        self._server.observations = []
        self._server.observation_lock = threading.Lock()
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self):
        return f"http://127.0.0.1:{self._server.server_address[1]}"

    @property
    def observations(self):
        with self._server.observation_lock:
            return list(self._server.observations)

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *_):
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=3)

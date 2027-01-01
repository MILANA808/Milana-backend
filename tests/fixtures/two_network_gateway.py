"""Disposable two-network gateway used only by the Chromium CI contract.

The test-only policy permits exactly one synthetic upstream IP. It deliberately
does not reuse the production public-IP policy; that policy remains covered by
the offline address-policy and pinned-connector tests.
"""
from __future__ import annotations

import ipaddress
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from security_poc.address_policy import Decision
import security_poc.egress_contract as egress_contract

BROWSER_GATEWAY_IP = "172.30.240.2"
ALLOWED_UPSTREAM_IP = "172.30.241.10"
REBOUND_UPSTREAM_IP = "172.30.241.11"
HOSTNAME = "fixture.aksi.test"


def _fixture_only_policy(answers, *, deny_networks=(), iana_registry=None):
    try:
        normalized = tuple(sorted({str(ipaddress.ip_address(value)) for value in answers}))
    except (TypeError, ValueError):
        return Decision(False, "malformed_test_answer_set", ())
    allowed = bool(normalized) and normalized == (ALLOWED_UPSTREAM_IP,)
    reason = "explicit_test_fixture_allowlist" if allowed else "outside_test_fixture_allowlist"
    return Decision(allowed, reason, normalized)


# The monkeypatch is confined to this disposable gateway process. It allows only
# the one test upstream IP and rejects the separate rebinding canary IP.
egress_contract.evaluate_answer_set = _fixture_only_policy

from tests.fixtures.dns_rebinding_proxy import ScriptedDnsWireServer, WireDnsResolver
from app.pinned_egress_proxy import (
    _PinnedProxyHandler,
    _ProxyServer,
    load_default_registry,
)


def main():
    dns_server = ScriptedDnsWireServer({
        HOSTNAME: [
            ([ALLOWED_UPSTREAM_IP], []),
            ([REBOUND_UPSTREAM_IP], []),
        ],
    })
    dns_server.__enter__()
    wire_resolver = WireDnsResolver(dns_server.address)

    def resolver(hostname, port):
        if hostname != HOSTNAME or port != 80:
            raise OSError("test gateway only permits the declared HTTP fixture origin")
        return wire_resolver.resolve_all(hostname)

    proxy = _ProxyServer(
        (BROWSER_GATEWAY_IP, 3128),
        load_default_registry(),
        (),
        resolver,
    )
    proxy_thread = threading.Thread(
        target=proxy.serve_forever,
        name="aksi-two-network-egress-proxy",
        daemon=True,
    )
    proxy_thread.start()

    class _ControlHandler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            return

        def _write_json(self, payload, status=200):
            body = json.dumps(payload, sort_keys=True).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            if self.path == "/health":
                return self._write_json({"status": "ready"})
            if self.path == "/state":
                return self._write_json({
                    "hostname": HOSTNAME,
                    "dns_queries": list(dns_server.queries),
                    "observations": proxy.observations,
                })
            return self._write_json({"error": "not found"}, 404)

    control = ThreadingHTTPServer(
        (BROWSER_GATEWAY_IP, 3129),
        _ControlHandler,
    )
    print(
        "GATEWAY_READY "
        + json.dumps({
            "browser_listener": f"{BROWSER_GATEWAY_IP}:3128",
            "control_listener": f"{BROWSER_GATEWAY_IP}:3129",
            "dns_fixture": dns_server.address,
            "hostname": HOSTNAME,
        }, sort_keys=True),
        flush=True,
    )
    try:
        control.serve_forever()
    finally:
        control.shutdown()
        control.server_close()
        proxy.shutdown()
        proxy.server_close()
        proxy_thread.join(timeout=3)
        dns_server.__exit__(None, None, None)


if __name__ == "__main__":
    main()

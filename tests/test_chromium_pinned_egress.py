"""Real Chromium -> app launcher -> pinned TCP proxy integration.

The only policy override permits disposable loopback HTTP/HTTPS fixtures. It is
test-scoped and does not change production policy. Chromium is launched through
the same app.browser_runtime helper used by app/api/browser_agent.py.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import os
import ssl
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from app.browser_runtime import launch_pinned_browser
from app.pinned_egress_proxy import PinnedEgressProxy
from security_poc.address_policy import Decision


RUN_TESTS = os.environ.get("AKSI_RUN_CHROMIUM_PROXY_TESTS") == "1"


class _FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.server.requests.append(self.path)
        if self.path == "/redirect-private":
            self.send_response(302)
            self.send_header("Location", "http://private.aksi.test/blocked")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"pinned-egress-ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        return


def _make_certificate(directory: Path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "aksi.test")])
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=1))
        .not_valid_after(now + dt.timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName("aksi.test")]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )
    cert_path = directory / "aksi-test-cert.pem"
    key_path = directory / "aksi-test-key.pem"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    return cert_path, key_path


@unittest.skipUnless(RUN_TESTS, "requires isolated Chromium proxy CI container")
class ChromiumPinnedEgressTests(unittest.TestCase):
    def test_browser_agent_launcher_uses_pinned_tcp_for_http_and_https(self):
        with tempfile.TemporaryDirectory(prefix="aksi-pinned-browser-") as temp:
            cert_path, key_path = _make_certificate(Path(temp))
            http_upstream = ThreadingHTTPServer(("127.0.0.1", 80), _FixtureHandler)
            https_upstream = ThreadingHTTPServer(("127.0.0.1", 443), _FixtureHandler)
            http_upstream.requests = []
            https_upstream.requests = []
            sni_observations = []
            tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            tls_context.load_cert_chain(str(cert_path), str(key_path))
            tls_context.set_servername_callback(
                lambda _sock, server_name, _ctx: sni_observations.append(server_name)
            )
            https_upstream.socket = tls_context.wrap_socket(
                https_upstream.socket, server_side=True
            )
            servers = (http_upstream, https_upstream)
            threads = [
                threading.Thread(target=server.serve_forever, daemon=True)
                for server in servers
            ]
            for thread in threads:
                thread.start()

            def resolver(hostname, requested_port):
                if hostname == "aksi.test" and requested_port in (80, 443):
                    return ("127.0.0.1",)
                if hostname == "private.aksi.test":
                    return ("10.0.0.7",)
                raise OSError("fixture resolver has no answer")

            def fixture_policy(answers, *, deny_networks=(), iana_registry=None):
                normalized = tuple(sorted(set(answers)))
                if normalized == ("127.0.0.1",):
                    return Decision(True, "explicit_test_loopback_fixture", normalized)
                return Decision(False, "test_private_destination_denied", normalized)

            async def exercise_browser():
                resources = await launch_pinned_browser(
                    headless=True,
                    proxy_factory=lambda: PinnedEgressProxy(resolver=resolver),
                )
                try:
                    page = resources["page"]
                    page.set_default_navigation_timeout(10000)
                    response = await page.goto("http://aksi.test/", wait_until="domcontentloaded")
                    self.assertIsNotNone(response)
                    self.assertEqual(response.status, 200)
                    self.assertIn("pinned-egress-ok", await page.locator("body").inner_text())

                    # The HTTPS CONNECT tunnel is still TCP-pinned by the proxy;
                    # Chromium performs TLS and sends the expected SNI itself.
                    https_page = await resources["context"].new_page()
                    await https_page.goto(
                        "https://aksi.test/",
                        wait_until="domcontentloaded",
                        timeout=10000,
                    )
                    self.assertIn("pinned-egress-ok", await https_page.locator("body").inner_text())

                    blocked = await page.goto(
                        "http://aksi.test/redirect-private",
                        wait_until="domcontentloaded",
                    )
                    self.assertIsNotNone(blocked)
                    self.assertEqual(blocked.status, 403)
                    return resources["proxy"].observations
                finally:
                    await resources["context"].close()
                    await resources["browser"].close()
                    await resources["pw"].stop()
                    resources["proxy"].close()

            try:
                # Trust the disposable self-signed certificate only in a fresh,
                # test-only context. The production launcher keeps TLS checks on.
                original_launcher = launch_pinned_browser

                async def fixture_launcher(**kwargs):
                    resources = await original_launcher(**kwargs)
                    await resources["context"].close()
                    resources["context"] = await resources["browser"].new_context(
                        ignore_https_errors=True
                    )
                    resources["page"] = await resources["context"].new_page()
                    return resources

                with patch(
                    "security_poc.egress_contract.evaluate_answer_set",
                    side_effect=fixture_policy,
                ), patch(
                    "tests.test_chromium_pinned_egress.launch_pinned_browser",
                    side_effect=fixture_launcher,
                ):
                    observations = asyncio.run(exercise_browser())

                self.assertTrue(observations, "Chromium did not traverse the pinned proxy")
                self.assertEqual(
                    {(item["hostname"], item["port"], item["connect_ip"]) for item in observations},
                    {("aksi.test", 80, "127.0.0.1"), ("aksi.test", 443, "127.0.0.1")},
                )
                self.assertEqual(http_upstream.requests, ["/", "/redirect-private"])
                self.assertEqual(https_upstream.requests, ["/"])
                self.assertIn("aksi.test", sni_observations)
                self.assertFalse(
                    any(item["hostname"] == "private.aksi.test" for item in observations),
                    observations,
                )
            finally:
                for server in servers:
                    server.shutdown()
                    server.server_close()
                for thread in threads:
                    thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()

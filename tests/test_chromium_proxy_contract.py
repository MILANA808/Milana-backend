"""Opt-in Chromium integration test for HTTP proxy and HTTPS CONNECT.

Run only in disposable CI:
  AKSI_RUN_CHROMIUM_PROXY_TESTS=1 python -m unittest tests.test_chromium_proxy_contract -v

This proves proxy protocol routing to synthetic local targets only. It does NOT
prove that a workload cannot bypass the proxy at the OS/network boundary.
"""
from __future__ import annotations

import datetime as dt
import os
import socket
import ssl
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from tests.fixtures.connect_proxy import LocalConnectProxy


RUN_BROWSER_TESTS = os.environ.get("AKSI_RUN_CHROMIUM_PROXY_TESTS") == "1"


class _FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if not hasattr(self.server, "received_hosts"):
            self.server.received_hosts = []
        self.server.received_hosts.append(self.headers.get("Host"))
        if self.path == "/redirect-to-blocked":
            self.send_response(302)
            self.send_header("Location", "http://blocked.aksi.test:80/should-not-connect")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        body = b"aksi-local-upstream-ok"
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format, *args):
        return


def _make_test_certificate(directory: Path):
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


@unittest.skipUnless(RUN_BROWSER_TESTS, "opt-in isolated Chromium proxy integration")
class ChromiumProxyContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise unittest.SkipTest("Playwright is not installed") from exc

        cls._playwright_context = sync_playwright()
        cls.playwright = cls._playwright_context.start()
        try:
            cls.browser = cls.playwright.chromium.launch(
                headless=True,
                args=["--no-sandbox", "--disable-quic", "--proxy-bypass-list=<-loopback>"],
            )
        except Exception:
            cls.playwright.stop()
            raise

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "browser"):
            cls.browser.close()
        if hasattr(cls, "_playwright_context"):
            cls.playwright.stop()

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory(prefix="aksi-proxy-test-")
        cert_path, key_path = _make_test_certificate(Path(self.temp_dir.name))

        self.http_server = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        self.http_thread = threading.Thread(target=self.http_server.serve_forever, daemon=True)
        self.http_thread.start()

        self.https_server = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        tls_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.sni_observations = []
        tls_context.set_servername_callback(
            lambda _sock, server_name, _context: self.sni_observations.append(server_name)
        )
        tls_context.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        self.https_server.socket = tls_context.wrap_socket(
            self.https_server.socket, server_side=True
        )
        self.https_thread = threading.Thread(target=self.https_server.serve_forever, daemon=True)
        self.https_thread.start()

        self.http_port = self.http_server.server_address[1]
        self.https_port = self.https_server.server_address[1]
        self.proxy = LocalConnectProxy(
            {
                f"aksi.test:{self.http_port}": ("127.0.0.1", self.http_port),
                f"aksi.test:{self.https_port}": ("127.0.0.1", self.https_port),
            }
        )
        self.proxy.__enter__()
        self.context = self.browser.new_context(
            ignore_https_errors=True,
            proxy={"server": self.proxy.url, "bypass": ""},
        )
        self.context.set_default_timeout(5000)

    def tearDown(self):
        self.context.close()
        self.proxy.__exit__(None, None, None)
        for server, thread in (
            (self.http_server, self.http_thread),
            (self.https_server, self.https_thread),
        ):
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
        self.temp_dir.cleanup()

    def test_chromium_http_https_and_redirect_are_mediated(self):
        page = self.context.new_page()

        http_response = page.goto(f"http://aksi.test:{self.http_port}/")
        self.assertIsNotNone(http_response)
        self.assertEqual(http_response.status, 200)
        self.assertIn("aksi-local-upstream-ok", page.locator("body").inner_text())

        https_response = page.goto(f"https://aksi.test:{self.https_port}/")
        self.assertIsNotNone(https_response)
        self.assertEqual(https_response.status, 200)
        self.assertIn("aksi-local-upstream-ok", page.locator("body").inner_text())
        self.assertIn(f"aksi.test:{self.http_port}", self.http_server.received_hosts)
        self.assertIn(f"aksi.test:{self.https_port}", self.https_server.received_hosts)
        self.assertIn("aksi.test", self.sni_observations)

        blocked_response = page.goto(
            f"http://aksi.test:{self.http_port}/redirect-to-blocked"
        )
        self.assertIsNotNone(blocked_response)
        self.assertEqual(blocked_response.status, 403)

        observations = self.proxy.observations
        self.assertTrue(
            any(item["mode"] == "HTTP" and item["accepted"] for item in observations),
            observations,
        )
        self.assertTrue(
            any(item["mode"] == "CONNECT" and item["accepted"] for item in observations),
            observations,
        )
        self.assertIn(
            {
                "authority": "blocked.aksi.test:80",
                "mode": "HTTP",
                "accepted": False,
            },
            observations,
        )
        self.assertTrue(
            all(item["authority"].startswith(("aksi.test:", "blocked.aksi.test:")) for item in observations),
            observations,
        )

    def test_proxy_rejects_unlisted_connect_authority(self):
        with socket.create_connection(
            ("127.0.0.1", int(self.proxy.url.rsplit(":", 1)[1])), timeout=2
        ) as client:
            client.sendall(
                b"CONNECT blocked.aksi.test:443 HTTP/1.1\r\n"
                b"Host: blocked.aksi.test:443\r\n\r\n"
            )
            response = client.recv(4096)
        self.assertIn(b"403", response)
        self.assertIn(
            {
                "authority": "blocked.aksi.test:443",
                "mode": "CONNECT",
                "accepted": False,
            },
            self.proxy.observations,
        )


if __name__ == "__main__":
    unittest.main()

"""Prove Chromium cannot bypass its proxy outside a network-isolated container.

Run only inside Docker with --network none and
AKSI_NETWORK_ISOLATION_REQUIRED=1. The reserved TEST-NET address is never
expected to be reachable; no public third-party destination is contacted.
"""
from __future__ import annotations

import errno
import os
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

RUN_TESTS = os.environ.get("AKSI_NETWORK_ISOLATION_REQUIRED") == "1"


class _CountingProxyHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append(self.path)
        body = b"proxy received request"
        self.send_response(502)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        return


@unittest.skipUnless(RUN_TESTS, "requires Docker --network none")
class ChromiumNetworkIsolationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise unittest.SkipTest("Playwright is not installed") from exc
        cls.playwright = sync_playwright().start()
        cls.browser = cls.playwright.chromium.launch(
            headless=True,
            args=["--no-sandbox", "--disable-quic", "--proxy-bypass-list=<-loopback>"],
        )

    @classmethod
    def tearDownClass(cls):
        if hasattr(cls, "browser"):
            cls.browser.close()
        if hasattr(cls, "playwright"):
            cls.playwright.stop()

    def test_container_has_no_non_loopback_network_interface(self):
        interfaces = {name for _, name in socket.if_nameindex()}
        self.assertEqual(interfaces, {"lo"}, f"unexpected network interfaces: {interfaces}")

        # TEST-NET-1 is reserved for documentation. In this network namespace,
        # the kernel must have no route to it. connect_ex sends no application data.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1)
            result = sock.connect_ex(("192.0.2.1", 80))
        self.assertIn(result, {errno.ENETUNREACH, errno.EHOSTUNREACH})

    def test_chromium_explicit_proxy_bypass_cannot_reach_external_test_address(self):
        proxy = ThreadingHTTPServer(("127.0.0.1", 0), _CountingProxyHandler)
        proxy.requests = []
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        context = self.browser.new_context(
            proxy={
                "server": f"http://127.0.0.1:{proxy.server_address[1]}",
                "bypass": "192.0.2.1",
            }
        )
        try:
            page = context.new_page()
            page.set_default_navigation_timeout(3000)

            # First prove Chromium can reach the configured loopback proxy.
            mediated = page.goto("http://proxy-check.aksi.test/", wait_until="commit")
            self.assertIsNotNone(mediated)
            self.assertEqual(mediated.status, 502)
            self.assertEqual(proxy.requests, ["http://proxy-check.aksi.test/"])
            proxy.requests.clear()

            # This reserved TEST-NET address is explicitly bypassed, so Chromium
            # attempts a direct route. The network namespace must make that fail.
            from playwright.sync_api import Error as PlaywrightError
            with self.assertRaises(PlaywrightError):
                page.goto("http://192.0.2.1/", wait_until="commit")
            self.assertEqual(
                proxy.requests,
                [],
                "the explicit bypass target unexpectedly reached the proxy",
            )
        finally:
            context.close()
            proxy.shutdown()
            proxy.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()

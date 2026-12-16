"""Real UDP DNS-wire + Chromium HTTP proxy DNS-rebinding smoke test.

This exercises an actual local DNS protocol exchange from the test proxy, not
the operating system resolver used by Chromium itself. All traffic stays on
loopback and the only allowed address is an explicit test fixture exception.
"""
from __future__ import annotations

import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from tests.fixtures.dns_rebinding_proxy import (
    DnsRebindingTestProxy,
    ScriptedDnsWireServer,
    WireDnsResolver,
)

RUN_TESTS = os.environ.get("AKSI_RUN_CHROMIUM_PROXY_TESTS") == "1"
HOSTNAME = "rebind.aksi.test"


class _UpstreamHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.request_count += 1
        body = b"first-dns-answer-reached-local-upstream"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_):
        return


@unittest.skipUnless(RUN_TESTS, "opt-in disposable Chromium/DNS integration")
class ChromiumDnsRebindingTests(unittest.TestCase):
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

    def setUp(self):
        self.upstream = ThreadingHTTPServer(("127.0.0.1", 0), _UpstreamHandler)
        self.upstream.request_count = 0
        self.upstream_thread = threading.Thread(target=self.upstream.serve_forever, daemon=True)
        self.upstream_thread.start()
        self.dns = ScriptedDnsWireServer(
            {
                HOSTNAME: [
                    (["127.0.0.1"], []),
                    (["10.0.0.7"], []),
                    (["127.0.0.1"], ["fd00::7"]),
                ]
            }
        )
        self.dns.__enter__()
        resolver = WireDnsResolver(self.dns.address)
        self.proxy = DnsRebindingTestProxy(
            hostname=HOSTNAME,
            upstream_port=self.upstream.server_address[1],
            resolver=resolver,
        )
        self.proxy.__enter__()
        self.context = self.browser.new_context(
            proxy={"server": self.proxy.url, "bypass": ""}
        )
        self.context.set_default_timeout(5000)

    def tearDown(self):
        self.context.close()
        self.proxy.__exit__(None, None, None)
        self.dns.__exit__(None, None, None)
        self.upstream.shutdown()
        self.upstream.server_close()
        self.upstream_thread.join(timeout=3)

    def test_real_dns_wire_rebinding_and_mixed_answers_fail_before_unsafe_connects(self):
        page = self.context.new_page()
        first = page.goto(f"http://{HOSTNAME}/")
        self.assertIsNotNone(first)
        self.assertEqual(first.status, 200)
        self.assertIn("first-dns-answer-reached-local-upstream", page.locator("body").inner_text())

        second = page.goto(f"http://{HOSTNAME}/")
        self.assertIsNotNone(second)
        self.assertEqual(second.status, 403)

        third = page.goto(f"http://{HOSTNAME}/")
        self.assertIsNotNone(third)
        self.assertEqual(third.status, 403)

        self.assertEqual(len(self.proxy.observations), 3, self.proxy.observations)
        self.assertEqual(self.proxy.observations[0], ("127.0.0.1",))
        self.assertEqual(self.proxy.observations[1], ("10.0.0.7",))
        self.assertEqual(
            set(self.proxy.observations[2]), {"127.0.0.1", "fd00::7"}
        )
        self.assertEqual(self.upstream.request_count, 1)
        a_queries = [item for item in self.dns.queries if item == (HOSTNAME, 1)]
        aaaa_queries = [item for item in self.dns.queries if item == (HOSTNAME, 28)]
        self.assertEqual(len(a_queries), 3, self.dns.queries)
        self.assertEqual(len(aaaa_queries), 3, self.dns.queries)


if __name__ == "__main__":
    unittest.main()

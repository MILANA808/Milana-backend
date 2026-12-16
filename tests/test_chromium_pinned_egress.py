"""Real Chromium -> pinned proxy -> literal-IP TCP connector integration.

The only policy override permits the disposable loopback HTTP fixture. It is
test-scoped and does not change production policy. The connector, DNS-plan
canonicalization, literal-IP dial, and peer audit are real code paths.
"""
from __future__ import annotations

import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from app.pinned_egress_proxy import PinnedEgressProxy
from security_poc.address_policy import Decision


RUN_TESTS = os.environ.get("AKSI_RUN_CHROMIUM_PROXY_TESTS") == "1"


class _FixtureHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        self.server.requests.append(self.path)
        if self.path == "/redirect-private":
            self.send_response(302)
            self.send_header("Location", "http://private.aksi.test:80/blocked")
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


@unittest.skipUnless(RUN_TESTS, "requires isolated Chromium proxy CI container")
class ChromiumPinnedEgressTests(unittest.TestCase):
    def test_chromium_http_and_redirect_use_pinned_tcp_connector(self):
        upstream = ThreadingHTTPServer(("127.0.0.1", 0), _FixtureHandler)
        upstream.requests = []
        upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        upstream_thread.start()
        port = upstream.server_address[1]

        def resolver(hostname, requested_port):
            if hostname == "aksi.test" and requested_port == port:
                return ("127.0.0.1",)
            if hostname == "private.aksi.test":
                return ("10.0.0.7",)
            raise OSError("fixture resolver has no answer")

        def fixture_policy(answers, *, deny_networks=(), iana_registry=None):
            normalized = tuple(sorted(set(answers)))
            if normalized == ("127.0.0.1",):
                return Decision(True, "explicit_test_loopback_fixture", normalized)
            return Decision(False, "test_private_destination_denied", normalized)

        proxy = PinnedEgressProxy(resolver=resolver).start()
        playwright = sync_playwright().start()
        browser = None
        context = None
        try:
            with patch(
                "security_poc.egress_contract.evaluate_answer_set",
                side_effect=fixture_policy,
            ):
                browser = playwright.chromium.launch(
                    headless=True,
                    args=[
                        "--no-sandbox",
                        "--disable-quic",
                        "--dns-prefetch-disable",
                        "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                        "--proxy-bypass-list=<-loopback>",
                    ],
                    proxy={"server": proxy.url, "bypass": ""},
                )
                context = browser.new_context()
                page = context.new_page()
                response = page.goto(f"http://aksi.test:{port}/", wait_until="domcontentloaded")
                self.assertIsNotNone(response)
                self.assertEqual(response.status, 200)
                self.assertIn("pinned-egress-ok", page.locator("body").inner_text())

                # A redirect to a private address is re-resolved and rejected
                # before open_pinned_tcp can dial it.
                blocked = page.goto(
                    f"http://aksi.test:{port}/redirect-private",
                    wait_until="domcontentloaded",
                )
                self.assertIsNotNone(blocked)
                self.assertEqual(blocked.status, 403)

            observations = proxy.observations
            self.assertTrue(observations, "Chromium did not traverse the pinned proxy")
            self.assertEqual(observations[0]["hostname"], "aksi.test")
            self.assertEqual(observations[0]["connect_ip"], "127.0.0.1")
            self.assertEqual(observations[0]["approved_addresses"], ["127.0.0.1"])
            self.assertEqual(upstream.requests, ["/", "/redirect-private"])
            self.assertFalse(
                any(item["hostname"] == "private.aksi.test" for item in observations),
                observations,
            )
        finally:
            if context is not None:
                context.close()
            if browser is not None:
                browser.close()
            playwright.stop()
            proxy.close()
            upstream.shutdown()
            upstream.server_close()
            upstream_thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()

"""Real Chromium -> app launcher -> pinned TCP proxy integration.

The only policy override permits the disposable loopback HTTP fixture. It is
test-scoped and does not change production policy. Chromium is launched through
the same app.browser_runtime helper used by app/api/browser_agent.py.
"""
from __future__ import annotations

import asyncio
import os
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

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


@unittest.skipUnless(RUN_TESTS, "requires isolated Chromium proxy CI container")
class ChromiumPinnedEgressTests(unittest.TestCase):
    def test_browser_agent_launcher_uses_pinned_tcp_and_rejects_private_redirect(self):
        upstream = ThreadingHTTPServer(("127.0.0.1", 80), _FixtureHandler)
        upstream.requests = []
        upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
        upstream_thread.start()

        def resolver(hostname, requested_port):
            if hostname == "aksi.test" and requested_port == 80:
                return ("127.0.0.1",)
            if hostname == "private.aksi.test":
                return ("10.0.0.7",)
            raise OSError("fixture resolver has no answer")

        def fixture_policy(answers, *, deny_networks=(), iana_registry=None):
            normalized = tuple(sorted(set(answers)))
            if normalized == ("127.0.0.1",):
                return Decision(True, "explicit_test_loopback_fixture", normalized)
            return Decision(False, "test_private_destination_denied", normalized)

        resources = None

        async def exercise_browser():
            nonlocal resources
            resources = await launch_pinned_browser(
                headless=True,
                proxy_factory=lambda: PinnedEgressProxy(resolver=resolver),
            )
            page = resources["page"]
            response = await page.goto("http://aksi.test/", wait_until="domcontentloaded")
            self.assertIsNotNone(response)
            self.assertEqual(response.status, 200)
            self.assertIn("pinned-egress-ok", await page.locator("body").inner_text())

            blocked = await page.goto(
                "http://aksi.test/redirect-private",
                wait_until="domcontentloaded",
            )
            self.assertIsNotNone(blocked)
            self.assertEqual(blocked.status, 403)

        try:
            with patch(
                "security_poc.egress_contract.evaluate_answer_set",
                side_effect=fixture_policy,
            ):
                asyncio.run(exercise_browser())

            observations = resources["proxy"].observations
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
            if resources is not None:
                async def cleanup():
                    await resources["context"].close()
                    await resources["browser"].close()
                    await resources["pw"].stop()
                asyncio.run(cleanup())
                resources["proxy"].close()
            upstream.shutdown()
            upstream.server_close()
            upstream_thread.join(timeout=3)


if __name__ == "__main__":
    unittest.main()

import socket
import unittest
from unittest import mock

from security_poc.egress_contract import PinnedConnectionPlan
from security_poc.pinned_tcp import PinnedConnectError, open_pinned_tcp, wrap_pinned_tls


class LiteralPinnedTcpIntegrationTests(unittest.TestCase):
    def test_real_loopback_tcp_connection_uses_literal_peer(self):
        # Local-only listener: this test never contacts an external host.
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            listener.bind(("127.0.0.1", 443))
        except OSError as exc:
            listener.close()
            self.skipTest(f"loopback port 443 unavailable: {exc}")
        listener.listen(1)
        plan = PinnedConnectionPlan("local-test.invalid", 443, ("127.0.0.1",), "127.0.0.1", "local-test.invalid")
        client = accepted = None
        try:
            client = open_pinned_tcp(plan, timeout=2.0)
            accepted, _ = listener.accept()
            self.assertEqual(client.getpeername()[0], "127.0.0.1")
            self.assertEqual(accepted.getsockname()[0], "127.0.0.1")
        finally:
            if accepted is not None:
                accepted.close()
            if client is not None:
                client.close()
            listener.close()

    def test_connector_rejects_ip_not_in_approved_answers(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "1.1.1.1", "example.com")
        with self.assertRaises(PinnedConnectError):
            open_pinned_tcp(plan)

    def test_tls_wrapper_requires_hostname_verification(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "example.com")
        context = mock.Mock()
        context.verify_mode = 0
        context.check_hostname = False
        with self.assertRaises(PinnedConnectError):
            wrap_pinned_tls(mock.Mock(), plan, context)


if __name__ == "__main__":
    unittest.main()

import socket
import unittest
from unittest import mock

from security_poc.egress_contract import PinnedConnectionPlan
from security_poc.iana_registry import IanaSpecialPurposeRegistry
from security_poc.pinned_tcp import PinnedConnectError, _dial_literal_ip, open_pinned_tcp, wrap_pinned_tls


REGISTRY = IanaSpecialPurposeRegistry.from_csv(
    "Address Block,Destination,Globally Reachable\n"
    "8.8.8.0/24,True,True\n"
    "1.1.1.0/24,True,True\n"
    "10.0.0.0/8,False,False\n"
)


class LiteralPinnedTcpIntegrationTests(unittest.TestCase):
    def test_literal_tcp_primitive_connects_to_local_listener_without_external_egress(self):
        # This tests only the low-level literal-IP socket primitive; it bypasses
        # public-address policy intentionally and never leaves loopback.
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        client = accepted = None
        try:
            client = _dial_literal_ip("127.0.0.1", port, 2.0)
            accepted, _ = listener.accept()
            self.assertEqual(client.getpeername()[0], "127.0.0.1")
            self.assertEqual(accepted.getsockname()[0], "127.0.0.1")
        finally:
            if accepted is not None:
                accepted.close()
            if client is not None:
                client.close()
            listener.close()

    def test_public_connector_revalidates_plan_before_dial(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "example.com")
        fake_socket = mock.Mock()
        fake_socket.getpeername.return_value = ("8.8.8.8", 443)
        with mock.patch("security_poc.pinned_tcp._dial_literal_ip", return_value=fake_socket) as dial:
            result = open_pinned_tcp(plan, iana_registry=REGISTRY)
        self.assertIs(result, fake_socket)
        dial.assert_called_once_with("8.8.8.8", 443, 5.0)

    def test_connector_rejects_non_positive_non_finite_and_boolean_timeout(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "example.com")
        for timeout in (0, -1, 60.1, 10**1000, float("nan"), float("inf"), True):
            with self.subTest(timeout=timeout):
                with mock.patch("security_poc.pinned_tcp._dial_literal_ip") as dial:
                    with self.assertRaises(PinnedConnectError):
                        open_pinned_tcp(plan, iana_registry=REGISTRY, timeout=timeout)
                dial.assert_not_called()

    def test_literal_dial_does_not_call_dns_resolver(self):
        listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        client = accepted = None
        try:
            port = listener.getsockname()[1]
            with mock.patch("socket.getaddrinfo", side_effect=AssertionError("DNS lookup attempted")):
                client = _dial_literal_ip("127.0.0.1", port, 2.0)
                accepted, _ = listener.accept()
            self.assertEqual(client.getpeername()[0], "127.0.0.1")
        finally:
            if accepted is not None:
                accepted.close()
            if client is not None:
                client.close()
            listener.close()

    def test_tls_wrapper_rejects_server_name_not_bound_to_plan(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "attacker.example")
        context = mock.Mock()
        context.verify_mode = 2
        context.check_hostname = True
        with self.assertRaises(PinnedConnectError):
            wrap_pinned_tls(mock.Mock(), plan, context, iana_registry=REGISTRY)

    def test_connector_rejects_inconsistent_plan_fields_before_dial(self):
        cases = (
            PinnedConnectionPlan("attacker.example", 443, ("8.8.8.8",), "8.8.8.8", "example.com"),
            PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "attacker.example"),
            PinnedConnectionPlan("example.com", 443, ("8.8.8.8", "1.1.1.1"), "1.1.1.1", "example.com"),
        )
        for plan in cases:
            with self.subTest(plan=plan):
                with mock.patch("security_poc.pinned_tcp._dial_literal_ip") as dial:
                    with self.assertRaises(PinnedConnectError):
                        open_pinned_tcp(plan, iana_registry=REGISTRY)
                dial.assert_not_called()

    def test_tls_wrapper_rejects_forged_plan_before_wrapping(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "1.1.1.1", "example.com")
        sock = mock.Mock()
        sock.getpeername.return_value = ("1.1.1.1", 443)
        context = mock.Mock()
        context.verify_mode = 2
        context.check_hostname = True
        with self.assertRaises(PinnedConnectError):
            wrap_pinned_tls(sock, plan, context, iana_registry=REGISTRY)
        context.wrap_socket.assert_not_called()

    def test_tls_wrapper_rejects_socket_with_wrong_connected_peer(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "example.com")
        sock = mock.Mock()
        sock.getpeername.return_value = ("127.0.0.1", 443)
        context = mock.Mock()
        context.verify_mode = 2
        context.check_hostname = True
        with self.assertRaises(PinnedConnectError):
            wrap_pinned_tls(sock, plan, context, iana_registry=REGISTRY)
        context.wrap_socket.assert_not_called()
        sock.close.assert_called_once()

    def test_tls_wrapper_uses_plan_hostname_after_peer_check(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "example.com")
        sock = mock.Mock()
        sock.getpeername.return_value = ("8.8.8.8", 443)
        context = mock.Mock()
        context.verify_mode = 2
        context.check_hostname = True
        wrapped = mock.Mock()
        context.wrap_socket.return_value = wrapped
        result = wrap_pinned_tls(sock, plan, context, iana_registry=REGISTRY)
        self.assertIs(result, wrapped)
        context.wrap_socket.assert_called_once_with(sock, server_hostname="example.com")

    def test_connector_rejects_private_answer_set_before_dial(self):
        plan = PinnedConnectionPlan("example.com", 443, ("127.0.0.1",), "127.0.0.1", "example.com")
        with mock.patch("security_poc.pinned_tcp._dial_literal_ip") as dial:
            with self.assertRaises(PinnedConnectError):
                open_pinned_tcp(plan, iana_registry=REGISTRY)
        dial.assert_not_called()

    def test_connector_rejects_ip_not_in_approved_answers(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "1.1.1.1", "example.com")
        with mock.patch("security_poc.pinned_tcp._dial_literal_ip") as dial:
            with self.assertRaises(PinnedConnectError):
                open_pinned_tcp(plan, iana_registry=REGISTRY)
        dial.assert_not_called()

    def test_tls_wrapper_requires_hostname_verification(self):
        plan = PinnedConnectionPlan("example.com", 443, ("8.8.8.8",), "8.8.8.8", "example.com")
        context = mock.Mock()
        context.verify_mode = 0
        context.check_hostname = False
        with self.assertRaises(PinnedConnectError):
            wrap_pinned_tls(mock.Mock(), plan, context, iana_registry=REGISTRY)


if __name__ == "__main__":
    unittest.main()

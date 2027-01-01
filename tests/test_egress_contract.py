import unittest

from security_poc.egress_contract import (
    EgressPlanRejected,
    build_pinned_connection_plan,
    connected_peer_matches_plan,
)
from security_poc.iana_registry import IanaSpecialPurposeRegistry


REGISTRY = IanaSpecialPurposeRegistry.from_csv(
    "Address Block,Destination,Globally Reachable\n"
    "8.8.8.0/24,True,True\n"
    "1.1.1.0/24,True,True\n"
    "10.0.0.0/8,False,False\n"
)


class PinnedEgressContractTests(unittest.TestCase):
    def test_plan_pins_literal_ip_and_keeps_hostname_only_for_tls(self):
        plan = build_pinned_connection_plan(
            "Example.COM.", 443, ["8.8.8.8"], iana_registry=REGISTRY
        )
        self.assertEqual(plan.hostname, "example.com")
        self.assertEqual(plan.connect_ip, "8.8.8.8")
        self.assertEqual(plan.tls_server_name, "example.com")
        self.assertEqual(plan.approved_addresses, ("8.8.8.8",))

    def test_mixed_public_private_answers_reject_entire_set(self):
        with self.assertRaises(EgressPlanRejected):
            build_pinned_connection_plan(
                "example.com", 443, ["8.8.8.8", "10.0.0.7"],
                iana_registry=REGISTRY,
            )

    def test_empty_answers_fail_closed(self):
        with self.assertRaises(EgressPlanRejected):
            build_pinned_connection_plan(
                "example.com", 443, [], iana_registry=REGISTRY
            )

    def test_non_web_ports_are_rejected(self):
        for port in (22, 53, 8080, 0, 65536, True):
            with self.subTest(port=port):
                with self.assertRaises(EgressPlanRejected):
                    build_pinned_connection_plan(
                        "example.com", port, ["8.8.8.8"],
                        iana_registry=REGISTRY,
                    )

    def test_rebinding_after_plan_creation_cannot_change_pinned_ip(self):
        # The second, hostile DNS answer is intentionally never consulted by
        # this pure planning function. A real connector must not re-resolve.
        dns_answers_before_validation = ["8.8.8.8"]
        plan = build_pinned_connection_plan(
            "rebind.test", 443, dns_answers_before_validation,
            iana_registry=REGISTRY,
        )
        dns_answers_after_validation = ["10.0.0.7"]
        self.assertEqual(dns_answers_after_validation, ["10.0.0.7"])
        self.assertEqual(plan.connect_ip, "8.8.8.8")
        self.assertNotIn("10.0.0.7", plan.approved_addresses)

    def test_peer_audit_accepts_exact_peer_and_rejects_mismatch(self):
        plan = build_pinned_connection_plan(
            "example.com", 443, ["8.8.8.8"], iana_registry=REGISTRY
        )
        self.assertTrue(connected_peer_matches_plan(plan, "8.8.8.8"))
        self.assertFalse(connected_peer_matches_plan(plan, "10.0.0.7"))
        self.assertFalse(connected_peer_matches_plan(plan, "not-an-ip"))

    def test_http_plan_does_not_set_tls_server_name(self):
        plan = build_pinned_connection_plan(
            "example.com", 80, ["8.8.8.8"], iana_registry=REGISTRY
        )
        self.assertEqual(plan.tls_server_name, "")

    def test_invalid_dns_hostnames_are_rejected(self):
        for hostname in (
            "", ".", "example..com", "example.com..", "example.com...", "-example.com", "example-.com",
            "example.com/path", "user@example.com", "localhost",
            "127.0.0.1", "2001:4860:4860::8888", "a" * 64 + ".com",
        ):
            with self.subTest(hostname=hostname):
                with self.assertRaises(EgressPlanRejected):
                    build_pinned_connection_plan(
                        hostname, 443, ["8.8.8.8"], iana_registry=REGISTRY
                    )

    def test_single_trailing_root_dot_is_normalized(self):
        plan = build_pinned_connection_plan(
            "example.com.", 443, ["8.8.8.8"], iana_registry=REGISTRY
        )
        self.assertEqual(plan.hostname, "example.com")
        self.assertEqual(plan.tls_server_name, "example.com")

    def test_unicode_hostname_is_normalized_to_idna_ascii(self):
        plan = build_pinned_connection_plan(
            "пример.рф", 443, ["8.8.8.8"], iana_registry=REGISTRY
        )
        self.assertEqual(plan.hostname, "xn--e1afmkfd.xn--p1ai")
        self.assertEqual(plan.tls_server_name, "xn--e1afmkfd.xn--p1ai")

    def test_peer_audit_normalizes_ipv4_mapped_ipv6(self):
        plan = build_pinned_connection_plan(
            "example.com", 443, ["8.8.8.8"], iana_registry=REGISTRY
        )
        self.assertTrue(connected_peer_matches_plan(plan, "::ffff:8.8.8.8"))


if __name__ == "__main__":
    unittest.main()

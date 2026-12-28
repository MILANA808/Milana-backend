import unittest

from security_poc.address_policy import evaluate_answer_set
from security_poc.iana_registry import IanaSpecialPurposeRegistry


IANA_FIXTURE = """Address Block,Name,Destination,Globally Reachable
192.88.99.0/24,Deprecated relay,,
192.88.99.2/32,Special anycast,True,False
198.51.100.0/24,Documentation,False,False
8.8.8.0/24,Example public block,True,True
"192.0.0.170/32, 192.0.0.171/32",NAT64 discovery,False,False
"""


def evaluate(answers, **kwargs):
    return evaluate_answer_set(
        answers,
        iana_registry=IanaSpecialPurposeRegistry.from_csv(IANA_FIXTURE),
        **kwargs,
    )


class AddressPolicyTests(unittest.TestCase):
    def test_missing_registry_fails_closed(self):
        result = evaluate_answer_set(["8.8.8.8"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "iana_registry_required")

    def test_invalid_registry_object_fails_closed(self):
        result = evaluate_answer_set(["8.8.8.8"], iana_registry=object())
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "iana_registry_required")

    def test_empty_registry_fails_closed(self):
        result = evaluate_answer_set(
            ["8.8.8.8"], iana_registry=IanaSpecialPurposeRegistry(entries=())
        )
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "iana_registry_required")

    def test_all_global_ipv4_answers_are_allowed(self):
        result = evaluate(["8.8.8.8", "1.1.1.1"])
        self.assertTrue(result.allowed)
        self.assertEqual(result.normalized_addresses, ("1.1.1.1", "8.8.8.8"))

    def test_global_ipv6_answer_is_allowed(self):
        self.assertTrue(evaluate(["2606:4700:4700::1111"]).allowed)

    def test_private_address_rejects_entire_mixed_answer_set(self):
        result = evaluate(["8.8.8.8", "10.0.0.7"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "non_global_address")

    def test_special_and_documentation_addresses_are_rejected(self):
        for address in ("127.0.0.1", "169.254.169.254", "192.0.2.10", "2001:db8::1"):
            with self.subTest(address=address):
                self.assertFalse(evaluate([address]).allowed)

    def test_ipv4_mapped_ipv6_is_normalized_before_classification(self):
        result = evaluate(["::ffff:127.0.0.1"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.normalized_addresses, ("127.0.0.1",))

    def test_ipv4_mapped_global_address_uses_ipv4_semantics(self):
        result = evaluate(["::ffff:8.8.8.8"])
        self.assertTrue(result.allowed)
        self.assertEqual(result.normalized_addresses, ("8.8.8.8",))

    def test_scoped_ipv6_is_rejected(self):
        result = evaluate(["fe80::1%lo"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "malformed_input")

    def test_empty_answers_fail_closed(self):
        result = evaluate([])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "empty_answer_set")

    def test_invalid_address_fails_closed(self):
        result = evaluate(["not-an-ip"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "malformed_input")

    def test_operator_specific_network_is_denied_even_if_global(self):
        result = evaluate(["8.8.8.8"], deny_networks=["8.8.8.0/24"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "operator_denied_network")

    def test_malformed_deny_network_fails_closed(self):
        result = evaluate(["8.8.8.8"], deny_networks=["10.0.0.1/8"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "malformed_input")

    def test_duplicate_answers_are_normalized(self):
        result = evaluate(["8.8.8.8", "8.8.8.8"])
        self.assertTrue(result.allowed)
        self.assertEqual(result.normalized_addresses, ("8.8.8.8",))

    def test_iana_non_global_ipv4_override_is_rejected(self):
        result = evaluate(["192.88.99.2"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "iana_registry_denied")

    def test_iana_non_global_ipv6_override_is_rejected(self):
        result = evaluate(["5f00::1"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "iana_non_global_special_range")

    def test_registry_most_specific_non_global_record_denies(self):
        result = evaluate(["192.88.99.2"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "iana_registry_denied")

    def test_registry_unflagged_parent_record_denies(self):
        result = evaluate(["192.88.99.3"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "iana_registry_denied")

    def test_registry_positive_special_record_can_pass(self):
        self.assertTrue(evaluate(["8.8.8.8"]).allowed)

    def test_registry_unlisted_global_address_uses_base_policy(self):
        self.assertTrue(evaluate(["1.1.1.1"]).allowed)

    def test_registry_does_not_override_base_non_global_denial(self):
        result = evaluate(["192.0.2.1"])
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "non_global_address")

    def test_combined_repository_snapshots_drive_policy_for_both_families(self):
        from pathlib import Path

        data_dir = Path(__file__).resolve().parents[1] / "security_poc" / "data"
        registry = IanaSpecialPurposeRegistry.from_csv_snapshots(
            (data_dir / "iana-ipv4-special-registry.csv").read_text(encoding="utf-8"),
            (data_dir / "iana-ipv6-special-registry.csv").read_text(encoding="utf-8"),
        )
        self.assertFalse(evaluate_answer_set(["5f00::1"], iana_registry=registry).allowed)
        self.assertFalse(evaluate_answer_set(["192.88.99.2"], iana_registry=registry).allowed)
        self.assertTrue(evaluate_answer_set(["64:ff9b::1"], iana_registry=registry).allowed)


if __name__ == "__main__":
    unittest.main()

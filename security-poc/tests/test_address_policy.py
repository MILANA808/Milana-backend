import unittest

from security_poc.address_policy import evaluate_answer_set


class AddressPolicyTests(unittest.TestCase):
    def test_all_global_ipv4_answers_are_allowed(self):
        decision = evaluate_answer_set(["8.8.8.8", "1.1.1.1"])
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.reason, "all_addresses_allowed")
        self.assertEqual(decision.normalized_addresses, ("1.1.1.1", "8.8.8.8"))

    def test_global_ipv6_answer_is_allowed(self):
        decision = evaluate_answer_set(["2606:4700:4700::1111"])
        self.assertTrue(decision.allowed)

    def test_private_address_rejects_entire_mixed_answer_set(self):
        decision = evaluate_answer_set(["8.8.8.8", "10.0.0.7"])
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "non_global_address")

    def test_loopback_link_local_and_documentation_ranges_are_rejected(self):
        for address in ("127.0.0.1", "169.254.169.254", "192.0.2.10", "2001:db8::1"):
            with self.subTest(address=address):
                self.assertFalse(evaluate_answer_set([address]).allowed)

    def test_ipv4_mapped_ipv6_is_normalized_before_classification(self):
        decision = evaluate_answer_set(["::ffff:127.0.0.1"])
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.normalized_addresses, ("127.0.0.1",))

    def test_ipv4_mapped_global_address_uses_ipv4_semantics(self):
        decision = evaluate_answer_set(["::ffff:8.8.8.8"])
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.normalized_addresses, ("8.8.8.8",))

    def test_scoped_ipv6_is_rejected(self):
        decision = evaluate_answer_set(["fe80::1%lo"])
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "malformed_input")

    def test_empty_answers_fail_closed(self):
        decision = evaluate_answer_set([])
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "empty_answer_set")

    def test_invalid_address_fails_closed(self):
        decision = evaluate_answer_set(["not-an-ip"])
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "malformed_input")

    def test_operator_specific_network_is_denied_even_if_global(self):
        decision = evaluate_answer_set(
            ["8.8.8.8"], deny_networks=["8.8.8.0/24"]
        )
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "operator_denied_network")

    def test_malformed_deny_network_fails_closed(self):
        decision = evaluate_answer_set(["8.8.8.8"], deny_networks=["10.0.0.1/8"])
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.reason, "malformed_input")

    def test_duplicate_answers_are_normalized(self):
        decision = evaluate_answer_set(["8.8.8.8", "8.8.8.8"])
        self.assertTrue(decision.allowed)
        self.assertEqual(decision.normalized_addresses, ("8.8.8.8",))


if __name__ == "__main__":
    unittest.main()

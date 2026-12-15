import unittest

from security_poc.iana_registry import IanaSpecialPurposeRegistry, RegistryFormatError


FIXTURE = """Address Block,Name,Destination,Globally Reachable
192.88.99.0/24,Deprecated relay,,
192.88.99.2/32,Special anycast,True,False
198.51.100.0/24,Documentation,False,False
8.8.8.0/24,Example public block,True,True
"192.0.0.170/32, 192.0.0.171/32",NAT64 discovery,False,False
"""


class IanaRegistryTests(unittest.TestCase):
    def setUp(self):
        self.registry = IanaSpecialPurposeRegistry.from_csv(FIXTURE)

    def test_longest_prefix_wins_over_parent(self):
        result = self.registry.evaluate("192.88.99.2")
        self.assertTrue(result.matched)
        self.assertFalse(result.allowed)
        self.assertEqual(result.network, "192.88.99.2/32")

    def test_unflagged_parent_is_denied(self):
        result = self.registry.evaluate("192.88.99.3")
        self.assertFalse(result.allowed)
        self.assertEqual(result.network, "192.88.99.0/24")

    def test_true_destination_and_global_reachability_allowed(self):
        self.assertTrue(self.registry.evaluate("8.8.8.8").allowed)

    def test_documentation_prefix_denied(self):
        self.assertFalse(self.registry.evaluate("198.51.100.7").allowed)

    def test_unlisted_address_is_not_claimed_allowed(self):
        result = self.registry.evaluate("1.1.1.1")
        self.assertFalse(result.matched)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "not_listed")

    def test_multi_prefix_csv_cell_is_supported(self):
        result = self.registry.evaluate("192.0.0.171")
        self.assertEqual(result.network, "192.0.0.171/32")
        self.assertFalse(result.allowed)

    def test_boolean_footnote_is_parsed(self):
        csv_text = """Address Block,Destination,Globally Reachable
8.8.8.0/24,True [1],True [2]
"""
        registry = IanaSpecialPurposeRegistry.from_csv(csv_text)
        self.assertTrue(registry.evaluate("8.8.8.8").allowed)

    def test_invalid_address_type_is_rejected(self):
        result = self.registry.evaluate(None)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "invalid_address")

    def test_missing_columns_fail_closed(self):
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv("Address Block,Name\n8.8.8.0/24,public\n")

    def test_conflicting_duplicate_prefix_fails_closed(self):
        csv_text = """Address Block,Destination,Globally Reachable
8.8.8.0/24,True,True
8.8.8.0/24,False,False
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_invalid_prefix_fails_closed(self):
        csv_text = """Address Block,Destination,Globally Reachable
8.8.8.1/24,True,True
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)


if __name__ == "__main__":
    unittest.main()

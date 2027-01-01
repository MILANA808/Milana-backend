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

    def test_na_footnote_is_conservatively_false(self):
        csv_text = """Address Block,Destination,Globally Reachable
2001::/32,True,N/A [2]
"""
        registry = IanaSpecialPurposeRegistry.from_csv(csv_text)
        self.assertFalse(registry.evaluate("2001::1").allowed)

    def test_unknown_boolean_value_fails_closed_with_parse_error(self):
        csv_text = """Address Block,Destination,Globally Reachable
8.8.8.0/24,Treu,True
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_invalid_address_type_is_rejected(self):
        result = self.registry.evaluate(None)
        self.assertFalse(result.allowed)
        self.assertEqual(result.reason, "invalid_address")

    def test_missing_columns_fail_closed(self):
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv("Address Block,Name\n8.8.8.0/24,public\n")

    def test_duplicate_required_header_fails_closed(self):
        csv_text = """Address Block,Destination,Globally Reachable,Destination
8.8.8.0/24,True,True,False
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_duplicate_optional_header_fails_closed(self):
        csv_text = """Address Block,Name,Destination,Globally Reachable,Name
8.8.8.0/24,Public,True,True,Shadow
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_blank_header_name_fails_closed(self):
        csv_text = """Address Block,Destination,Globally Reachable,
8.8.8.0/24,True,True,extra
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_malformed_csv_quoting_fails_closed(self):
        csv_text = 'Address Block,Destination,Globally Reachable\n"8.8.8.0/24,True,True\n'
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_conflicting_duplicate_prefix_fails_closed(self):
        csv_text = """Address Block,Destination,Globally Reachable
8.8.8.0/24,True,True
8.8.8.0/24,False,False
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_official_iana_header_and_blank_retired_record(self):
        csv_text = """Address Block,Name,RFC,Allocation Date,Termination Date,Source,Destination,Forwardable,Globally Reachable,Reserved-by-Protocol
192.88.99.0/24,Deprecated (6to4 Relay Anycast),[RFC 7526],2001-06,2015-03,,,,
192.88.99.2/32,6a44-relay anycast address,[RFC 6751],2012-10,N/A,True,True,True,False,False
"""
        registry = IanaSpecialPurposeRegistry.from_csv(csv_text)
        self.assertFalse(registry.evaluate("192.88.99.1").allowed)
        specific = registry.evaluate("192.88.99.2")
        self.assertEqual(specific.network, "192.88.99.2/32")
        self.assertFalse(specific.allowed)

    def test_official_iana_header_with_footnote_values(self):
        csv_text = """Address Block,Name,RFC,Allocation Date,Termination Date,Source,Destination,Forwardable,Globally Reachable,Reserved-by-Protocol
127.0.0.0/8,Loopback,[RFC 1122],1981-09,N/A,False [1],False [1],False [1],False [1],True
"""
        registry = IanaSpecialPurposeRegistry.from_csv(csv_text)
        self.assertFalse(registry.evaluate("127.0.0.1").allowed)

    def test_extra_csv_columns_fail_closed(self):
        csv_text = """Address Block,Name,Destination,Globally Reachable
8.8.8.0/24,Public,True,True,unexpected
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_invalid_prefix_fails_closed(self):
        csv_text = """Address Block,Destination,Globally Reachable
8.8.8.1/24,True,True
"""
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv(csv_text)

    def test_normalized_official_ipv4_snapshot_parses_all_prefixes(self):
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "security_poc" / "data" / "iana-ipv4-special-registry.csv"
        registry = IanaSpecialPurposeRegistry.from_csv(path.read_text(encoding="utf-8"))
        self.assertEqual(len(registry.entries), 26)
        self.assertFalse(registry.evaluate("192.88.99.2").allowed)
        self.assertTrue(registry.evaluate("192.0.0.9").allowed)
        self.assertFalse(registry.evaluate("192.0.0.1").allowed)

    def test_normalized_official_ipv6_snapshot_parses_all_prefixes(self):
        from pathlib import Path

        path = Path(__file__).resolve().parents[1] / "security_poc" / "data" / "iana-ipv6-special-registry.csv"
        registry = IanaSpecialPurposeRegistry.from_csv(path.read_text(encoding="utf-8"))
        self.assertEqual(len(registry.entries), 25)
        self.assertTrue(registry.evaluate("64:ff9b::1").allowed)
        self.assertFalse(registry.evaluate("5f00::1").allowed)
        self.assertFalse(registry.evaluate("2001::1").allowed)
        self.assertTrue(registry.evaluate("2001:1::3").allowed)

    def test_combined_ipv4_ipv6_snapshots_have_all_entries(self):
        from pathlib import Path

        data_dir = Path(__file__).resolve().parents[1] / "security_poc" / "data"
        ipv4 = (data_dir / "iana-ipv4-special-registry.csv").read_text(encoding="utf-8")
        ipv6 = (data_dir / "iana-ipv6-special-registry.csv").read_text(encoding="utf-8")
        registry = IanaSpecialPurposeRegistry.from_csv_snapshots(ipv4, ipv6)
        self.assertEqual(len(registry.entries), 51)
        self.assertFalse(registry.evaluate("192.88.99.2").allowed)
        self.assertFalse(registry.evaluate("5f00::1").allowed)
        self.assertTrue(registry.evaluate("64:ff9b::1").allowed)

    def test_combining_conflicting_snapshots_fails_closed(self):
        with self.assertRaises(RegistryFormatError):
            IanaSpecialPurposeRegistry.from_csv_snapshots(
                "Address Block,Destination,Globally Reachable\n8.8.8.0/24,True,True\n",
                "Address Block,Destination,Globally Reachable\n8.8.8.0/24,False,False\n",
            )

    def test_snapshot_manifest_sha256_matches_normalized_files(self):
        import hashlib
        import json
        from pathlib import Path

        data_dir = Path(__file__).resolve().parents[1] / "security_poc" / "data"
        manifest = json.loads((data_dir / "iana-registry-manifest.json").read_text(encoding="utf-8"))
        for key in ("ipv4", "ipv6"):
            record = manifest["registries"][key]
            payload = (data_dir / record["file"]).read_bytes()
            self.assertEqual(hashlib.sha256(payload).hexdigest(), record["sha256"])


if __name__ == "__main__":
    unittest.main()

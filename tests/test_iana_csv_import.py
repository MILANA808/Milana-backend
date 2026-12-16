import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from security_poc.import_iana_csv import (
    SourceCSVError,
    import_snapshots,
    normalize_iana_csv,
)


HEADER = "Address Block,Name,Destination,Globally Reachable\r\n"
IPV4 = (
    HEADER
    + "8.8.8.0/24,Example,True,True\r\n"
    + "192.88.99.0/24,Deprecated,,\r\n"
    + "192.88.99.2/32,Specific,True,False\r\n"
).encode()
IPV6 = (
    HEADER
    + "::1/128,Loopback,False,False\r\n"
    + "64:ff9b::/96,Translation,True,True\r\n"
).encode()


class IanaCsvImportTests(unittest.TestCase):
    def test_normalization_is_deterministic_and_preserves_flags(self):
        normalized, metadata = normalize_iana_csv(IPV4, "ipv4")
        self.assertEqual(
            normalized.decode(),
            "Address Block,Destination,Globally Reachable\n"
            "8.8.8.0/24,True,True\n"
            "192.88.99.0/24,,\n"
            "192.88.99.2/32,True,False\n",
        )
        self.assertEqual(metadata["source_sha256"], hashlib.sha256(IPV4).hexdigest())
        self.assertEqual(metadata["source_rows"], 3)
        self.assertEqual(metadata["parsed_prefix_entries"], 3)

    def test_utf8_bom_is_accepted_and_source_hash_covers_original_bytes(self):
        raw = b"\xef\xbb\xbf" + IPV4
        _, metadata = normalize_iana_csv(raw, "ipv4")
        self.assertEqual(metadata["source_sha256"], hashlib.sha256(raw).hexdigest())

    def test_wrong_address_family_is_rejected(self):
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(IPV6, "ipv4")

    def test_unknown_boolean_is_rejected(self):
        raw = (HEADER + "8.8.8.0/24,Example,Tru,True\r\n").encode()
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_missing_required_column_is_rejected(self):
        raw = b"Address Block,Destination\n8.8.8.0/24,True\n"
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_duplicate_header_is_rejected(self):
        raw = b"Address Block,Destination,Destination,Globally Reachable\n"
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_blank_header_name_is_rejected(self):
        raw = b"Address Block,Destination,Globally Reachable,\\n"
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_whitespace_duplicate_header_is_rejected(self):
        raw = b"Address Block,Destination, Destination ,Globally Reachable\\n"
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_extra_csv_fields_are_rejected(self):
        raw = (HEADER + "8.8.8.0/24,Example,True,True,extra\r\n").encode()
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_blank_address_block_is_rejected(self):
        raw = (HEADER + ",Example,True,True\r\n").encode()
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_truncated_row_is_rejected_but_explicit_blank_flags_are_allowed(self):
        raw = (HEADER + "8.8.8.0/24,Example,True\r\n").encode()
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_malformed_csv_quoting_is_rejected(self):
        raw = (HEADER + '"unterminated,Example,True,True\r\n').encode()
        with self.assertRaises(SourceCSVError):
            normalize_iana_csv(raw, "ipv4")

    def test_import_and_check_mode_are_reproducible(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            ipv4 = root / "raw4.csv"
            ipv6 = root / "raw6.csv"
            out = root / "data"
            ipv4.write_bytes(IPV4)
            ipv6.write_bytes(IPV6)
            first = import_snapshots(ipv4, ipv6, out)
            second = import_snapshots(ipv4, ipv6, out, check=True)
            self.assertEqual(first, second)
            manifest = json.loads((out / "iana-raw-import-manifest.json").read_text())
            self.assertEqual(manifest["registries"]["ipv4"]["source_rows"], 3)
            self.assertTrue((out / "iana-ipv4-special-registry.csv").is_file())


if __name__ == "__main__":
    unittest.main()

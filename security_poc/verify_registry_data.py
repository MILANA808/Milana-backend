"""Verify the checked-in normalized IANA registry snapshots offline.

This verifies repository integrity and parser consistency, not authenticity or
freshness of the upstream IANA source documents.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

from .iana_registry import IanaSpecialPurposeRegistry

DATA_DIR = Path(__file__).resolve().parent / "data"
MANIFEST_PATH = DATA_DIR / "iana-registry-manifest.json"
EXPECTED = {
    "ipv4": ("iana-ipv4-special-registry.csv", 4, 26),
    "ipv6": ("iana-ipv6-special-registry.csv", 6, 25),
}


def verify_registry_data() -> dict[str, object]:
    manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    if manifest.get("format") != "AKSI normalized IANA registry snapshot manifest v1":
        raise ValueError("unsupported registry manifest format")
    if manifest.get("normalization") is None or manifest.get("retrieved_on") is None:
        raise ValueError("manifest is missing normalization or retrieval date")
    date.fromisoformat(manifest["retrieved_on"])

    records = manifest.get("registries")
    if not isinstance(records, dict) or set(records) != set(EXPECTED):
        raise ValueError("manifest must contain exactly ipv4 and ipv6 records")

    summary: dict[str, object] = {}
    for family, (expected_file, expected_version, expected_count) in EXPECTED.items():
        record = records[family]
        if record.get("file") != expected_file:
            raise ValueError(f"{family}: unexpected snapshot filename")
        source_url = record.get("source_url", "")
        parsed_url = urlparse(source_url)
        if parsed_url.scheme != "https" or parsed_url.hostname != "www.iana.org":
            raise ValueError(f"{family}: source URL is not an HTTPS IANA URL")
        date.fromisoformat(record["iana_last_updated"])

        path = DATA_DIR / expected_file
        payload = path.read_bytes()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != record.get("sha256"):
            raise ValueError(f"{family}: SHA-256 mismatch")
        text = payload.decode("utf-8")
        source_rows = sum(1 for _ in csv.reader(io.StringIO(text))) - 1
        if source_rows != record.get("source_table_rows"):
            raise ValueError(f"{family}: manifest source-row count mismatch")
        registry = IanaSpecialPurposeRegistry.from_csv(text)
        if len(registry.entries) != expected_count:
            raise ValueError(
                f"{family}: expected {expected_count} parsed prefixes, got {len(registry.entries)}"
            )
        wrong_family = [
            str(entry.network)
            for entry in registry.entries
            if entry.network.version != expected_version
        ]
        if wrong_family:
            raise ValueError(f"{family}: contains prefixes from another IP family")
        if record.get("parsed_prefix_entries") != expected_count:
            raise ValueError(f"{family}: manifest parsed-prefix count mismatch")
        summary[family] = {
            "sha256": digest,
            "parsed_prefix_entries": len(registry.entries),
            "status": "verified",
        }

    return {
        "status": "verified",
        "scope": "repository_integrity_and_parser_consistency_only",
        "registries": summary,
    }


def main() -> int:
    result = verify_registry_data()
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

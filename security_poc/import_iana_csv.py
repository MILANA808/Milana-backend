"""Reproducibly normalize official IANA special-purpose registry CSV files.

The caller obtains the raw CSV files from the official IANA URLs and supplies
local paths. This module is offline: it never downloads or probes a host.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
from pathlib import Path
from typing import Any

from .iana_registry import IanaSpecialPurposeRegistry, RegistryFormatError

COLUMNS = ("Address Block", "Destination", "Globally Reachable")
REGISTRIES = {
    "ipv4": ("iana-ipv4-special-registry-1.csv", 4, "iana-ipv4-special-registry.csv"),
    "ipv6": ("iana-ipv6-special-registry-1.csv", 6, "iana-ipv6-special-registry.csv"),
}
SOURCE_URLS = {
    "ipv4": "https://www.iana.org/assignments/iana-ipv4-special-registry/iana-ipv4-special-registry-1.csv",
    "ipv6": "https://www.iana.org/assignments/iana-ipv6-special-registry/iana-ipv6-special-registry-1.csv",
}


class SourceCSVError(ValueError):
    """Raised when an upstream IANA CSV is incomplete or malformed."""


def normalize_iana_csv(raw: bytes, family: str) -> tuple[bytes, dict[str, Any]]:
    if family not in REGISTRIES:
        raise SourceCSVError(f"unsupported registry family: {family}")
    if not isinstance(raw, bytes) or not raw:
        raise SourceCSVError("source CSV must be non-empty bytes")
    try:
        source_text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise SourceCSVError("source CSV must be UTF-8") from exc

    try:
        reader = csv.DictReader(io.StringIO(source_text, newline=""), strict=True)
        fieldnames = reader.fieldnames
        source_rows = list(reader)
    except csv.Error as exc:
        raise SourceCSVError(f"malformed source CSV: {exc}") from exc
    if fieldnames is None:
        raise SourceCSVError("source CSV has no header")
    normalized_headers = [name.strip() if name is not None else "" for name in fieldnames]
    if any(not name for name in normalized_headers):
        raise SourceCSVError("source CSV contains a blank column name")
    if len(normalized_headers) != len(set(normalized_headers)):
        raise SourceCSVError("source CSV contains duplicate column names")
    reader.fieldnames = normalized_headers
    missing = set(COLUMNS) - set(normalized_headers)
    if missing:
        raise SourceCSVError(f"source CSV missing required columns: {sorted(missing)}")

    output = io.StringIO(newline="")
    writer = csv.writer(output, lineterminator="\n")
    writer.writerow(COLUMNS)
    rows = 0
    expected_version = REGISTRIES[family][1]
    for row_number, row in enumerate(source_rows, start=2):
        if None in row:
            raise SourceCSVError(f"unexpected extra fields at source row {row_number}")
        if any(row.get(column) is None for column in COLUMNS):
            raise SourceCSVError(f"missing CSV field at source row {row_number}")
        block = (row.get("Address Block") or "").strip()
        if not block:
            raise SourceCSVError(f"blank Address Block at source row {row_number}")
        destination = (row.get("Destination") or "").strip()
        globally_reachable = (row.get("Globally Reachable") or "").strip()
        writer.writerow((block, destination, globally_reachable))
        rows += 1

    normalized = output.getvalue().encode("utf-8")
    try:
        parsed = IanaSpecialPurposeRegistry.from_csv(normalized.decode("utf-8"))
    except RegistryFormatError as exc:
        raise SourceCSVError(f"normalized registry failed validation: {exc}") from exc
    wrong_family = [
        str(entry.network) for entry in parsed.entries
        if entry.network.version != expected_version
    ]
    if wrong_family:
        raise SourceCSVError(f"{family} source contains wrong-family prefixes: {wrong_family}")
    metadata = {
        "family": family,
        "source_url": SOURCE_URLS[family],
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "source_rows": rows,
        "normalized_sha256": hashlib.sha256(normalized).hexdigest(),
        "parsed_prefix_entries": len(parsed.entries),
    }
    return normalized, metadata


def import_snapshots(ipv4_path: Path, ipv6_path: Path, output_dir: Path, check: bool = False) -> dict[str, Any]:
    inputs = {"ipv4": ipv4_path, "ipv6": ipv6_path}
    if check:
        if not output_dir.is_dir():
            raise SourceCSVError(f"check output directory does not exist: {output_dir}")
    else:
        output_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "format": "AKSI raw IANA CSV import manifest v1",
        "normalization": "UTF-8 CSV with Address Block, Destination, Globally Reachable columns; LF line endings; standard CSV quoting.",
        "registries": {},
    }
    for family, source_path in inputs.items():
        raw = source_path.read_bytes()
        normalized, metadata = normalize_iana_csv(raw, family)
        output_name = REGISTRIES[family][2]
        destination = output_dir / output_name
        if check:
            if not destination.is_file() or destination.read_bytes() != normalized:
                raise SourceCSVError(f"{family}: normalized output differs from {destination}")
        else:
            destination.write_bytes(normalized)
        manifest["registries"][family] = metadata

    manifest_path = output_dir / "iana-raw-import-manifest.json"
    manifest_bytes = (json.dumps(manifest, indent=2, sort_keys=True) + "\n").encode("utf-8")
    if check:
        if not manifest_path.is_file() or manifest_path.read_bytes() != manifest_bytes:
            raise SourceCSVError(f"import manifest differs from {manifest_path}")
    else:
        manifest_path.write_bytes(manifest_bytes)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ipv4", type=Path, required=True, help="path to downloaded official IPv4 CSV")
    parser.add_argument("--ipv6", type=Path, required=True, help="path to downloaded official IPv6 CSV")
    parser.add_argument("--output-dir", type=Path, default=Path("security_poc/data"))
    parser.add_argument("--check", action="store_true", help="compare generated outputs without writing")
    args = parser.parse_args()
    result = import_snapshots(args.ipv4, args.ipv6, args.output_dir, check=args.check)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

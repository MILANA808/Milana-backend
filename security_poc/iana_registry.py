"""Strict parser for IANA special-purpose IPv4/IPv6 CSV snapshots.

This module performs no network access. Callers must supply the exact CSV bytes
or text obtained and independently versioned by the application.
"""
from __future__ import annotations

import csv
import ipaddress
import io
import re
from dataclasses import dataclass
from typing import Iterable

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

_REQUIRED_COLUMNS = {"Address Block", "Destination", "Globally Reachable"}
_BOOL = re.compile(r"^(true|false)(?:\s*\[\d+\])?$", re.IGNORECASE)
_NOT_APPLICABLE = re.compile(r"^n/a(?:\s*\[\d+\])?$", re.IGNORECASE)


@dataclass(frozen=True)
class RegistryEntry:
    network: IPNetwork
    destination: bool
    globally_reachable: bool


@dataclass(frozen=True)
class IanaDecision:
    matched: bool
    allowed: bool
    network: str | None
    reason: str


class RegistryFormatError(ValueError):
    """Raised when a registry snapshot is incomplete or ambiguous."""


def _registry_bool(value: str | None) -> bool:
    if value is None or not value.strip():
        return False
    normalized = value.strip()
    match = _BOOL.fullmatch(normalized)
    if match:
        return match.group(1).lower() == "true"
    if _NOT_APPLICABLE.fullmatch(normalized):
        return False
    raise RegistryFormatError(f"unrecognized IANA boolean value: {normalized!r}")


def _parse_blocks(value: str) -> Iterable[IPNetwork]:
    # Some IANA cells contain multiple comma-separated prefixes.
    for item in value.split(","):
        item = item.strip()
        if not item:
            raise RegistryFormatError("empty address block")
        try:
            yield ipaddress.ip_network(item, strict=True)
        except ValueError as exc:
            raise RegistryFormatError(f"invalid address block: {item}") from exc


@dataclass(frozen=True)
class IanaSpecialPurposeRegistry:
    entries: tuple[RegistryEntry, ...]

    @classmethod
    def from_csv(cls, content: str) -> "IanaSpecialPurposeRegistry":
        if not isinstance(content, str) or not content.strip():
            raise RegistryFormatError("empty registry snapshot")
        try:
            reader = csv.DictReader(io.StringIO(content), strict=True)
            raw_headers = reader.fieldnames
        except csv.Error as exc:
            raise RegistryFormatError(f"malformed CSV header: {exc}") from exc
        if raw_headers is None:
            raise RegistryFormatError("required IANA CSV columns are missing")
        # DictReader silently overwrites earlier values when a header name is
        # duplicated. Reject ambiguous headers before reading any records.
        headers = [name.strip() if name is not None else "" for name in raw_headers]
        if any(not name for name in headers):
            raise RegistryFormatError("blank CSV header name")
        if len(headers) != len(set(headers)):
            raise RegistryFormatError("duplicate CSV header name")
        reader.fieldnames = headers
        if not _REQUIRED_COLUMNS.issubset(headers):
            raise RegistryFormatError("required IANA CSV columns are missing")

        entries: dict[tuple[int, int, int], RegistryEntry] = {}
        try:
            for row_number, row in enumerate(reader, start=2):
                if None in row:
                    raise RegistryFormatError(f"unexpected extra CSV fields at row {row_number}")
                block = (row.get("Address Block") or "").strip()
                if not block:
                    raise RegistryFormatError(f"missing Address Block at row {row_number}")
                destination = _registry_bool(row.get("Destination"))
                globally_reachable = _registry_bool(row.get("Globally Reachable"))
                for network in _parse_blocks(block):
                    key = (network.version, int(network.network_address), network.prefixlen)
                    entry = RegistryEntry(network, destination, globally_reachable)
                    previous = entries.get(key)
                    if previous is not None and previous != entry:
                        raise RegistryFormatError(f"conflicting duplicate prefix: {network}")
                    entries[key] = entry
        except csv.Error as exc:
            raise RegistryFormatError(f"malformed CSV record: {exc}") from exc

        if not entries:
            raise RegistryFormatError("registry contains no address blocks")
        ordered = tuple(sorted(
            entries.values(),
            key=lambda entry: (entry.network.version, int(entry.network.network_address), entry.network.prefixlen),
        ))
        return cls(ordered)

    @classmethod
    def from_csv_snapshots(cls, *contents: str) -> "IanaSpecialPurposeRegistry":
        """Combine separately sourced IPv4 and IPv6 registry CSV snapshots."""
        if not contents:
            raise RegistryFormatError("no registry snapshots supplied")
        combined: dict[tuple[int, int, int], RegistryEntry] = {}
        for content in contents:
            parsed = cls.from_csv(content)
            for entry in parsed.entries:
                key = (
                    entry.network.version,
                    int(entry.network.network_address),
                    entry.network.prefixlen,
                )
                previous = combined.get(key)
                if previous is not None and previous != entry:
                    raise RegistryFormatError(
                        f"conflicting duplicate prefix across snapshots: {entry.network}"
                    )
                combined[key] = entry
        ordered = tuple(sorted(
            combined.values(),
            key=lambda entry: (
                entry.network.version,
                int(entry.network.network_address),
                entry.network.prefixlen,
            ),
        ))
        return cls(ordered)

    def evaluate(self, address: str | IPAddress) -> IanaDecision:
        if isinstance(address, str):
            try:
                parsed = ipaddress.ip_address(address)
            except ValueError:
                return IanaDecision(False, False, None, "invalid_address")
        elif isinstance(address, (ipaddress.IPv4Address, ipaddress.IPv6Address)):
            parsed = address
        else:
            return IanaDecision(False, False, None, "invalid_address")

        matches = [
            entry for entry in self.entries
            if entry.network.version == parsed.version and parsed in entry.network
        ]
        if not matches:
            return IanaDecision(False, False, None, "not_listed")
        # Longest-prefix match: a more-specific registration overrides its parent.
        entry = max(matches, key=lambda item: item.network.prefixlen)
        allowed = entry.destination and entry.globally_reachable
        return IanaDecision(
            True,
            allowed,
            str(entry.network),
            "globally_reachable" if allowed else "not_globally_reachable",
        )

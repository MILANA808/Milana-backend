"""Offline-only IP answer-set policy for AKSI Browser Security PoC 0.1."""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Iterable

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
IPNetwork = ipaddress.IPv4Network | ipaddress.IPv6Network

# Conservative overrides for special-purpose ranges where Python 3.13.5
# reports is_global=True while the IANA registry says Globally Reachable=False.
# These are deliberately denied as whole prefixes; this may reject exceptional
# sub-allocations, which is safer for this PoC than permitting an ambiguous range.
IANA_NON_GLOBAL_OVERRIDE_NETWORKS = (
    "192.88.99.0/24",  # Deprecated 6to4 relay anycast; IANA marks .2 not globally reachable.
    "5f00::/16",       # Segment Routing (SRv6) SIDs; IANA Globally Reachable=False.
)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    reason: str
    normalized_addresses: tuple[str, ...]


def _parse_address(value: str) -> IPAddress:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError("address must be a non-empty, whitespace-free string")
    if "%" in value:
        raise ValueError("scoped IPv6 addresses are not accepted")
    address = ipaddress.ip_address(value)
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped
    return address


def _parse_deny_networks(networks: Iterable[str]) -> tuple[IPNetwork, ...]:
    parsed: list[IPNetwork] = []
    for value in networks:
        if not isinstance(value, str) or not value or value != value.strip():
            raise ValueError("deny network must be a non-empty string")
        parsed.append(ipaddress.ip_network(value, strict=True))
    return tuple(parsed)


def evaluate_answer_set(
    answers: Iterable[str],
    *,
    deny_networks: Iterable[str] = (),
) -> Decision:
    """Fail closed unless every answer is globally reachable and not denied.

    The caller must pass the complete A and AAAA answer set from a trusted,
    controlled resolver. This function intentionally performs no DNS lookup.
    """
    try:
        raw_answers = tuple(answers)
        if not raw_answers:
            return Decision(False, "empty_answer_set", ())
        special_deny = _parse_deny_networks(IANA_NON_GLOBAL_OVERRIDE_NETWORKS)
        operator_deny = _parse_deny_networks(deny_networks)
        parsed = tuple(_parse_address(value) for value in raw_answers)
    except (TypeError, ValueError):
        return Decision(False, "malformed_input", ())

    normalized = tuple(sorted({str(address) for address in parsed}))
    for address in parsed:
        if not address.is_global:
            return Decision(False, "non_global_address", normalized)
        if any(
            address.version == network.version and address in network
            for network in special_deny
        ):
            return Decision(False, "iana_non_global_special_range", normalized)
        if any(
            address.version == network.version and address in network
            for network in operator_deny
        ):
            return Decision(False, "operator_denied_network", normalized)

    return Decision(True, "all_addresses_allowed", normalized)

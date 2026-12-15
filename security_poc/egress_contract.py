"""Pure, offline contract model for DNS-safe egress connection planning.

This module performs no DNS lookups, socket operations, or network requests.
It specifies the data that a real egress connector must consume: validate the
complete resolver answer set, then connect to one of those literal IPs while
retaining the hostname only for TLS SNI / HTTP authority.
"""
from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from typing import Iterable

from .address_policy import evaluate_answer_set
from .iana_registry import IanaSpecialPurposeRegistry


class EgressPlanRejected(ValueError):
    """Raised when an egress connection plan cannot be safely constructed."""


@dataclass(frozen=True)
class PinnedConnectionPlan:
    hostname: str
    port: int
    approved_addresses: tuple[str, ...]
    connect_ip: str
    tls_server_name: str


def build_pinned_connection_plan(
    hostname: str,
    port: int,
    resolver_answers: Iterable[str],
    *,
    iana_registry: IanaSpecialPurposeRegistry,
    deny_networks: Iterable[str] = (),
) -> PinnedConnectionPlan:
    """Build a deterministic plan; a real connector must dial connect_ip literally.

    All A/AAAA answers supplied by the trusted resolver are evaluated together.
    Any forbidden or malformed member rejects the whole set. The hostname is
    retained only as the TLS server name; it is not the TCP connect target.
    """
    if not isinstance(hostname, str):
        raise EgressPlanRejected("hostname must be a string")
    normalized_host = hostname.rstrip(".").lower()
    if (
        not normalized_host
        or normalized_host != normalized_host.strip()
        or any(character.isspace() for character in normalized_host)
        or "/" in normalized_host
        or "@" in normalized_host
    ):
        raise EgressPlanRejected("invalid hostname")
    if isinstance(port, bool) or not isinstance(port, int) or port not in (80, 443):
        raise EgressPlanRejected("only ports 80 and 443 are permitted")

    decision = evaluate_answer_set(
        resolver_answers,
        deny_networks=deny_networks,
        iana_registry=iana_registry,
    )
    if not decision.allowed:
        raise EgressPlanRejected(f"resolver answer set rejected: {decision.reason}")
    if not decision.normalized_addresses:
        raise EgressPlanRejected("resolver returned no approved addresses")

    # The choice is deterministic. A connector must dial this literal IP and
    # must not resolve normalized_host again between validation and connect.
    connect_ip = decision.normalized_addresses[0]
    return PinnedConnectionPlan(
        hostname=normalized_host,
        port=port,
        approved_addresses=decision.normalized_addresses,
        connect_ip=connect_ip,
        tls_server_name=normalized_host if port == 443 else "",
    )


def connected_peer_matches_plan(plan: PinnedConnectionPlan, actual_peer_ip: str) -> bool:
    """Compare observed TCP peer with the pinned IP (post-connect audit check).

    This check detects a connector that dialed a different peer, but cannot undo
    a connection that already escaped. Enforce pinning before connect as well.
    """
    try:
        actual = ipaddress.ip_address(actual_peer_ip)
        expected = ipaddress.ip_address(plan.connect_ip)
    except (TypeError, ValueError):
        return False
    if isinstance(actual, ipaddress.IPv6Address) and actual.ipv4_mapped:
        actual = actual.ipv4_mapped
    if isinstance(expected, ipaddress.IPv6Address) and expected.ipv4_mapped:
        expected = expected.ipv4_mapped
    return actual == expected

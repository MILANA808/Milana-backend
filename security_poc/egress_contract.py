"""Pure, offline contract model for DNS-safe egress connection planning.

This module performs no DNS lookups, socket operations, or network requests.
It specifies the data that a real egress connector must consume: validate the
complete resolver answer set, then connect to one of those literal IPs while
retaining the hostname only for TLS SNI / HTTP authority.
"""
from __future__ import annotations

import ipaddress
import re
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
    if hostname.endswith(".."):
        raise EgressPlanRejected("invalid hostname")
    raw_host = hostname[:-1] if hostname.endswith(".") else hostname
    if not raw_host or raw_host != raw_host.strip():
        raise EgressPlanRejected("invalid hostname")
    try:
        normalized_host = raw_host.encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise EgressPlanRejected("invalid internationalized hostname") from exc
    if len(normalized_host) > 253 or "." not in normalized_host:
        raise EgressPlanRejected("hostname must be a public-style DNS name")
    labels = normalized_host.split(".")
    if any(
        not label
        or len(label) > 63
        or re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", label) is None
        for label in labels
    ):
        raise EgressPlanRejected("invalid DNS hostname label")
    try:
        ipaddress.ip_address(normalized_host)
    except ValueError:
        pass
    else:
        raise EgressPlanRejected("IP literals are not accepted as hostnames")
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

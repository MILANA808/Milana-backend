"""Literal-IP TCP connector for an already validated pinned plan.

The planner validates DNS answers. This connector revalidates the supplied
answer set immediately before connecting and never resolves the hostname.
"""
from __future__ import annotations

import ipaddress
import math
import socket
import ssl
from typing import Iterable

from .egress_contract import (
    EgressPlanRejected,
    PinnedConnectionPlan,
    build_pinned_connection_plan,
    connected_peer_matches_plan,
)
from .iana_registry import IanaSpecialPurposeRegistry


class PinnedConnectError(ConnectionError):
    """Raised when a pinned connection cannot be established safely."""


def _dial_literal_ip(address: str, port: int, timeout: float) -> socket.socket:
    """Low-level literal-IP dial; private so policy callers use open_pinned_tcp."""
    parsed = ipaddress.ip_address(address)
    family = socket.AF_INET6 if parsed.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        target = (str(parsed), port, 0, 0) if family == socket.AF_INET6 else (str(parsed), port)
        sock.connect(target)
        return sock
    except Exception:
        sock.close()
        raise


def open_pinned_tcp(
    plan: PinnedConnectionPlan,
    *,
    iana_registry: IanaSpecialPurposeRegistry,
    deny_networks: Iterable[str] = (),
    timeout: float = 5.0,
) -> socket.socket:
    """Revalidate plan addresses, dial only its literal IP, then audit peer."""
    if not isinstance(plan, PinnedConnectionPlan):
        raise PinnedConnectError("a pinned connection plan is required")
    if isinstance(plan.port, bool) or not isinstance(plan.port, int) or plan.port not in (80, 443):
        raise PinnedConnectError("only ports 80 and 443 are permitted")
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise PinnedConnectError("timeout must be a finite number between 0 and 60 seconds")
    try:
        timeout_value = float(timeout)
    except (OverflowError, ValueError):
        raise PinnedConnectError("timeout must be a finite number between 0 and 60 seconds")
    if not math.isfinite(timeout_value) or not 0 < timeout_value <= 60:
        raise PinnedConnectError("timeout must be a finite number between 0 and 60 seconds")
    try:
        deny_networks = tuple(deny_networks)
        canonical_plan = build_pinned_connection_plan(
            plan.hostname,
            plan.port,
            plan.approved_addresses,
            iana_registry=iana_registry,
            deny_networks=deny_networks,
        )
    except (EgressPlanRejected, TypeError, ValueError) as exc:
        raise PinnedConnectError("connection plan failed canonical revalidation") from exc
    if canonical_plan != plan:
        raise PinnedConnectError("connection plan fields are inconsistent or non-canonical")
    address = ipaddress.ip_address(canonical_plan.connect_ip)
    sock = _dial_literal_ip(str(address), canonical_plan.port, timeout_value)
    try:
        peer = sock.getpeername()[0]
        if not connected_peer_matches_plan(canonical_plan, peer):
            raise PinnedConnectError("connected peer differs from pinned IP")
        return sock
    except Exception:
        sock.close()
        raise


def wrap_pinned_tls(
    sock: socket.socket,
    plan: PinnedConnectionPlan,
    context: ssl.SSLContext,
    *,
    iana_registry: IanaSpecialPurposeRegistry,
    deny_networks: Iterable[str] = (),
) -> ssl.SSLSocket:
    """Revalidate the plan and peer before TLS with hostname verification.

    The function takes ownership of the TCP socket: if validation or the TLS
    handshake fails, the underlying socket is closed.
    """
    try:
        if not isinstance(plan, PinnedConnectionPlan):
            raise PinnedConnectError("a pinned connection plan is required")
        if plan.port != 443 or not plan.tls_server_name:
            raise PinnedConnectError("TLS is only available for HTTPS plans")
        try:
            deny_networks = tuple(deny_networks)
            canonical_plan = build_pinned_connection_plan(
                plan.hostname,
                plan.port,
                plan.approved_addresses,
                iana_registry=iana_registry,
                deny_networks=deny_networks,
            )
        except (EgressPlanRejected, TypeError, ValueError) as exc:
            raise PinnedConnectError("TLS connection plan failed canonical revalidation") from exc
        if canonical_plan != plan:
            raise PinnedConnectError("TLS connection plan fields are inconsistent or non-canonical")
        if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
            raise PinnedConnectError("TLS context must verify certificates and hostnames")
        try:
            peer = sock.getpeername()[0]
        except (AttributeError, OSError, TypeError, IndexError) as exc:
            raise PinnedConnectError("connected TCP peer could not be verified before TLS") from exc
        if not connected_peer_matches_plan(canonical_plan, peer):
            raise PinnedConnectError("TCP peer differs from pinned IP before TLS")
        return context.wrap_socket(sock, server_hostname=canonical_plan.tls_server_name)
    except Exception:
        try:
            sock.close()
        except (AttributeError, OSError):
            pass
        raise

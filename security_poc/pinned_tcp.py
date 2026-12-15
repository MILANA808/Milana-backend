"""Literal-IP TCP connector for an already validated pinned plan.

The planner validates the complete DNS answer set. This module never resolves
the hostname: it creates an address-family-specific socket and connects using
the plan literal IP. Hostname is used only for TLS SNI by the TLS wrapper.
"""
from __future__ import annotations

import ipaddress
import socket
import ssl

from .egress_contract import PinnedConnectionPlan, connected_peer_matches_plan


class PinnedConnectError(ConnectionError):
    """Raised when a pinned connection cannot be established safely."""


def open_pinned_tcp(plan: PinnedConnectionPlan, *, timeout: float = 5.0) -> socket.socket:
    """Connect to the literal approved IP, then verify the observed peer.

    The caller must obtain plan from build_pinned_connection_plan using a
    trusted resolver and current address policy. This function performs no DNS
    lookup and refuses a connect_ip not present in the approved answer tuple.
    """
    if not isinstance(plan, PinnedConnectionPlan):
        raise PinnedConnectError("a validated pinned connection plan is required")
    if isinstance(plan.port, bool) or not isinstance(plan.port, int) or plan.port not in (80, 443):
        raise PinnedConnectError("only ports 80 and 443 are permitted")
    try:
        address = ipaddress.ip_address(plan.connect_ip)
        approved = {ipaddress.ip_address(item) for item in plan.approved_addresses}
    except (TypeError, ValueError) as exc:
        raise PinnedConnectError("invalid pinned IP address") from exc
    if address not in approved:
        raise PinnedConnectError("connect IP is not in the approved answer set")
    family = socket.AF_INET6 if address.version == 6 else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        target = (str(address), plan.port, 0, 0) if family == socket.AF_INET6 else (str(address), plan.port)
        sock.connect(target)
        peer = sock.getpeername()[0]
        if not connected_peer_matches_plan(plan, peer):
            raise PinnedConnectError("connected peer differs from pinned IP")
        return sock
    except Exception:
        sock.close()
        raise


def wrap_pinned_tls(sock: socket.socket, plan: PinnedConnectionPlan, context: ssl.SSLContext) -> ssl.SSLSocket:
    """Wrap pinned TCP while retaining certificate and hostname verification."""
    if plan.port != 443 or not plan.tls_server_name:
        raise PinnedConnectError("TLS is only available for HTTPS plans")
    if context.verify_mode != ssl.CERT_REQUIRED or not context.check_hostname:
        raise PinnedConnectError("TLS context must verify certificates and hostnames")
    return context.wrap_socket(sock, server_hostname=plan.tls_server_name)

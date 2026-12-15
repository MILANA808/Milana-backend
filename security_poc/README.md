# AKSI Browser Security PoC 0.1

Status: experimental, offline-only policy test harness. This is **not** a production proxy, firewall, DNS resolver, or proof of browser egress isolation.

## Scope

This PoC evaluates already-resolved IP address sets supplied by deterministic test fixtures. It performs no DNS queries, socket operations, HTTP requests, scans, or probes. It tests one narrow property:

> A destination set is rejected unless every supplied address is globally reachable according to the pinned Python `ipaddress` policy and none belongs to an operator-supplied deny network.

The policy rejects an entire answer set if it is empty, malformed, contains any non-global address, or contains an address in an explicitly configured deployment-specific deny range. IPv4-mapped IPv6 addresses are normalized to their embedded IPv4 address before evaluation. Scoped IPv6 literals are rejected.

## Source and compatibility policy

- Python standard-library `ipaddress`; minimum Python version: 3.13.
- Python documents `is_global` as based on the IANA IPv4/IPv6 Special-Purpose Address Registries. Python 3.13 corrected several false positives and false negatives.
- Registry sources:
  - https://www.iana.org/assignments/iana-ipv4-special-registry
  - https://www.iana.org/assignments/iana-ipv6-special-registry
- Python docs: https://docs.python.org/3/library/ipaddress.html

The Python runtime version must be pinned in any later executable deployment. A future release should vendor dated IANA CSV snapshots, verify their hashes, and compare runtime classification against them before relying on this helper in a security boundary.

## Run

```sh
python -m unittest discover -s tests -p 'test_browser_security_address_policy.py' -v
```

No third-party packages are required.

## Explicit non-goals

This PoC does **not** prove:
- that a proxy connects to the exact IP address it validated;
- resistance to DNS rebinding or resolver cache races;
- redirect, CONNECT, WebSocket, QUIC, WebRTC, or browser bypass resistance;
- that a host/container firewall is correctly configured;
- security of Envoy, Chromium, Render, or AKSI as a whole.

Those require an isolated integration test environment and observation at the network boundary. Do not use this module as the sole SSRF control in production.

## Rights and safety

Tests use only synthetic address literals and deterministic local fixtures. No third-party hosts are contacted. No third-party source code is copied into this PoC. The implementation uses Python's standard library. The repository's existing license and notices remain authoritative.

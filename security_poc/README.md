# AKSI Browser Security PoC 0.1

Status: experimental offline address-policy PoC plus an optional test-only Chromium proxy-protocol harness. This is **not** a production proxy, firewall, DNS resolver, or proof of browser egress isolation.

## Scope

This PoC evaluates already-resolved IP address sets supplied by deterministic test fixtures. It performs no DNS queries, socket operations, HTTP requests, scans, or probes. It tests one narrow property:

> A destination set is rejected unless every supplied address is globally reachable according to the pinned Python `ipaddress` policy, is outside the explicit IANA compatibility-deny ranges, and is outside operator-supplied deny networks.

The policy rejects an entire answer set if it is empty, malformed, contains any non-global address, or contains an address in an explicitly denied range. IPv4-mapped IPv6 addresses are normalized to their embedded IPv4 address before evaluation. Scoped IPv6 literals are rejected.

## IANA registry parser (wired into the offline answer-set policy)

`security_poc/iana_registry.py` adds an offline CSV parser for the IANA IPv4/IPv6 Special-Purpose Address Registries. It:
- requires the `Address Block`, `Destination`, and `Globally Reachable` columns;
- treats blank fields and explicit IANA `N/A` values as false; rejects unknown or malformed boolean values with a parse error;
- accepts IANA boolean footnote suffixes such as `True [1]`;
- supports a quoted CSV cell containing multiple comma-separated prefixes;
- rejects blank or duplicate CSV headers, malformed CSV quoting, malformed prefixes, and conflicting duplicate records;
- applies longest-prefix matching so a more-specific entry takes precedence over a parent prefix;
- requires both `Destination` and `Globally Reachable` to be true for a matched registry entry to be allowed.

Integration: `evaluate_answer_set(..., iana_registry=registry)` requires a non-empty parsed registry object; a missing, invalid, or empty registry fails closed. If a longest-prefix IANA record matches, both Destination and Globally Reachable must be true or the address is rejected. An unlisted address is not approved by IANA; it falls back to the base Python `is_global` policy for ordinary global-unicast space. The two conservative compatibility-deny ranges remain active even when a registry is supplied. The caller must provide a complete, dated, integrity-checked registry snapshot. The repository now includes normalized extracts of the complete public IANA HTML tables, with a manifest recording source URLs, IANA update dates, row counts, normalization, and SHA-256 digests. These are repository-generated CSV files, not byte-for-byte copies of IANA's downloadable CSV files. Tests cover both synthetic fixtures and the normalized table extracts; this does not establish that the source is currently fresh or that the extraction process is independently verified.

## Source and compatibility policy

- Uses Python standard-library `ipaddress`. The repository CI for this revision ran under Python 3.11.18; this does not establish identical classification semantics across Python versions.
- Python documents `is_global` as based on the IANA IPv4/IPv6 Special-Purpose Address Registries. Python 3.13 corrected several false positives and false negatives. Pin the runtime used by any deployment and run the address-policy suite on that exact version.
- Registry sources:
  - https://www.iana.org/assignments/iana-ipv4-special-registry
  - https://www.iana.org/assignments/iana-ipv6-special-registry
- Python docs: https://docs.python.org/3/library/ipaddress.html

A local check on Python 3.13.5 found two conservative-override cases where `is_global` returned true while the IANA registry marks the corresponding special-purpose range as not globally reachable:
- `192.88.99.0/24` (deprecated 6to4 relay anycast; the IANA entry for `192.88.99.2/32` has Globally Reachable=False).
- `5f00::/16` (Segment Routing / SRv6 SIDs; Globally Reachable=False).

Both prefixes are therefore rejected by the integrated registry policy even when the runtime reports `is_global=True`. The IPv4 compatibility override denies the whole /24, not just the listed /32; the IPv6 compatibility override denies the whole /16. This is intentionally conservative and may reject addresses that might have exceptional use.

The two overrides are **not a complete copy of the IANA registries**. The normalized extracts in `security_poc/data/` are derived from the official IANA HTML tables, whose update dates and source URLs are recorded in `iana-registry-manifest.json`. The manifest hashes the exact normalized CSV files in this repository; it does not claim to hash IANA's original CSV or XML bytes. Review the extraction against the source tables before relying on these files. The offline verifier `python -m security_poc.verify_registry_data` is now part of the backend test workflow. It checks manifest structure, HTTPS IANA source hostnames, retrieval/update date syntax, exact file SHA-256, source row counts, parsed-prefix counts, and IPv4/IPv6 family separation. This verifies consistency of checked-in artifacts only; it does not fetch IANA, prove the HTML extraction was complete, authenticate the upstream data, or establish freshness. The next step is an independently reproducible extraction from archived upstream source material.

## Run

```sh
python -m unittest discover -s tests -p 'test_browser_security_address_policy.py' -v
python -m unittest discover -s tests -p 'test_iana_registry.py' -v
```

No third-party packages are required.

## Chromium direct-egress isolation smoke test

`tests/fixtures/network-isolation.Dockerfile` builds a separate minimal Playwright/Chromium test image. CI runs all three Chromium suites (HTTP/HTTPS/CONNECT, DNS rebinding, and explicit proxy-bypass denial) inside this image with Docker `--network none`, drops Linux capabilities, and applies process/memory limits. Browser installation and its OS dependencies happen during image build on Debian; the test container itself has no external network. Inside that network namespace the test asserts that only the loopback interface exists and that a TCP connection to the reserved documentation address `192.0.2.1` has no route.

The isolated container job runs both the direct-egress bypass test and the DNS-wire rebinding integration test. The Chromium test first proves that the configured loopback HTTP proxy is reachable. It then configures an explicit proxy-bypass exception for `192.0.2.1` and attempts a direct navigation to that reserved TEST-NET address. The navigation must fail and the proxy must record no request for the bypassed target. No public third-party host is contacted.

This is evidence that the disposable test container has no non-loopback network interface and that Chromium cannot reach the reserved test address through a direct bypass in that namespace. It does **not** prove production host firewall policy, isolation of a real browser deployment, proxy-to-upstream egress, Envoy behavior, or a full default-deny deployment topology. The proxy and browser run in the same container for this test; the local loopback services remain mutually reachable.

CI builds the isolated image from `python:3.12-slim`, installs `playwright==1.61.0` and Chromium with its Debian dependencies, and installs the test-only cryptography dependency. The base image and apt package set are not pinned by digest, so this is not yet a bit-for-bit reproducible image build. This exact Dockerfile and all five Chromium tests passed in CI on commit `f62b37004fe688335de5fe1d544236c37ebc8f30`.

## Local DNS wire-protocol rebinding integration

`tests/fixtures/dns_rebinding_proxy.py` contains a minimal UDP DNS wire server, a DNS client that requests both A and AAAA records, and a test-only HTTP proxy. `tests/test_chromium_dns_rebinding.py` drives Chromium through that proxy.

The scripted DNS server returns:
1. First resolution: A = `127.0.0.1`, AAAA = no records. The test-only proxy explicitly permits this exact loopback address and connects to a disposable local HTTP upstream using the returned literal IP.
2. Second resolution of the same hostname: A = `10.0.0.7`, AAAA = no records. The proxy rejects the complete answer set and returns HTTP 403 before opening an upstream connection.
3. Third resolution: A = `127.0.0.1` and AAAA = `fd00::7`. The proxy rejects the mixed answer set as a whole before opening an upstream connection.

The test asserts three real UDP A queries and three real UDP AAAA queries, the public/private answer change, rejection of a mixed A/AAAA set, exactly one successful local upstream connection, and denial of both unsafe requests. This validates the fixture's DNS wire exchange and per-request resolution behavior.

**Scope limits:** Chromium sends HTTP to the proxy; the proxy, not Chromium's OS resolver, sends DNS wire queries to the controlled DNS server. The loopback allow rule is an explicit test-only exception and must never be copied into production policy. This is not a production resolver, Envoy integration, DNSSEC validation, TTL/cache/CNAME test, TLS/CONNECT test, or OS-level egress-isolation proof. It demonstrates that this specific proxy fixture revalidates a real UDP DNS answer set on each request and refuses the scripted private address before connecting.

The test is included in the opt-in GitHub Actions Chromium job and can be run with:

```sh
AKSI_RUN_CHROMIUM_PROXY_TESTS=1 PYTHONPATH=. python -m unittest tests.test_chromium_dns_rebinding -v
```

## Scripted DNS rebinding contract fixture

`tests/fixtures/controlled_resolver.py` is a deterministic in-memory test fixture. It returns successive complete synthetic A+AAAA answer sets for each request. `tests/test_controlled_resolver_contract.py` verifies that:
- a new request obtains a fresh answer set;
- a hostname changing from a permitted public test address to a private address is rejected on the next request;
- mixed A/AAAA sets are rejected as a whole;
- a dual-stack public test set is retained by the planner.

This fixture is not a DNS server and does not send DNS wire queries. It does not test DNS TTLs, caching, CNAME chains, resolver implementation, Chromium resolver behavior, or a real proxy's DNS integration. It tests only that the planner's caller revalidates each synthetic complete answer set. Run it with:

```sh
python -m unittest tests.test_controlled_resolver_contract -v
```

## Optional local Chromium proxy protocol test

The separate opt-in test `tests/test_chromium_proxy_contract.py` runs in the GitHub Actions workflow **AKSI Chromium Proxy Contract**. It starts disposable loopback HTTP and HTTPS upstream servers, generates a temporary self-signed certificate, and starts the test-only `tests/fixtures/connect_proxy.py` proxy. The proxy maps only exact synthetic `aksi.test:port` authorities to those local upstreams.

The test verifies:
- Chromium sends HTTP requests through the configured proxy;
- Chromium uses HTTP CONNECT for HTTPS;
- the original HTTP Host authority and TLS SNI hostname are preserved;
- an HTTP redirect to an unlisted synthetic hostname is rejected by the fixture;
- an unlisted CONNECT authority is rejected.

Run it in a disposable environment after installing the project's requirements and Playwright Chromium:

```sh
python -m playwright install chromium
AKSI_RUN_CHROMIUM_PROXY_TESTS=1 PYTHONPATH=. python -m unittest tests.test_chromium_proxy_contract -v
```

Important limits: the browser context deliberately ignores certificate errors for the ephemeral self-signed test certificate, so this test does **not** validate certificate-chain or hostname-verification enforcement. The fixture uses a static exact-host mapping, performs no DNS lookup, and connects only to local test servers. It is not Envoy, not a DNS rebinding test, and not a network firewall. It does not prove that Chromium or another process cannot bypass a proxy at the OS/network boundary. A successful run demonstrates only that this Chromium version can be driven through this synthetic HTTP/CONNECT proxy and that the fixture rejects the tested unlisted authorities.

## Explicit non-goals

This PoC does **not** prove:
- that a proxy connects to the exact IP address it validated;
- resistance to DNS rebinding or resolver cache races;
- hostile redirect handling beyond the one synthetic redirect covered by the local fixture;
- production CONNECT, WebSocket, QUIC, WebRTC, or browser bypass resistance;
- TLS certificate-chain or hostname-verification enforcement in the Chromium integration test;
- that a host/container firewall is correctly configured;
- security of Envoy, Chromium, Render, or AKSI as a whole.

Those require an isolated integration test environment and observation at the network boundary. Do not use this module as the sole SSRF control in production.

## Rights and safety

Tests use only synthetic address literals and deterministic local fixtures. No third-party hosts are contacted. No third-party source code is copied into this PoC. The implementation uses Python's standard library. The repository's existing license and notices remain authoritative.

## Reproducible import from original IANA CSV

The checked-in CSV extracts were originally normalized from the public HTML tables. To reproduce them from IANA's downloadable CSV files, download both original files from these official links:

- IPv4: https://www.iana.org/assignments/iana-ipv4-special-registry/iana-ipv4-special-registry-1.csv
- IPv6: https://www.iana.org/assignments/iana-ipv6-special-registry/iana-ipv6-special-registry-1.csv

Then run from the repository root:

```sh
python -m security_poc.import_iana_csv --ipv4 /path/to/iana-ipv4-special-registry-1.csv --ipv6 /path/to/iana-ipv6-special-registry-1.csv
```

This writes deterministic three-column normalized CSV files and `iana-raw-import-manifest.json`. The generated manifest records the SHA-256 of the exact raw source bytes as well as normalized output hashes and row/prefix counts. To verify that a later import reproduces existing generated outputs without modifying them, run the same command with `--check`.

The importer itself is offline and never fetches URLs. The user must obtain the raw CSV files directly from IANA. A successful import proves byte-level provenance for the supplied local files and deterministic normalization; it does not prove that the local files were downloaded securely unless their acquisition is independently verified. Do not overwrite the current checked-in normalized snapshots until the imported output has been reviewed and compared.

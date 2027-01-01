# Egress gateway acceptance contract 0.1

Status: design and test specification only. No proxy, Envoy configuration, firewall rule, browser session, cloud resource, or production setting is created or changed by this document.

This document defines the evidence required before AKSI Browser Actions may claim that browser egress is constrained against SSRF and DNS rebinding. Passing the existing offline unit tests is not sufficient.

## Security invariant

For every browser-originated network connection:

1. The egress component obtains the complete A and AAAA answer set from its controlled resolver.
2. It rejects the destination unless every answer passes the versioned address policy and operator deny-list.
3. It selects one approved literal IP and opens the upstream TCP connection to that literal IP. No second hostname resolution may occur between validation and connect.
4. For HTTPS, the original normalized hostname is used for TLS SNI and certificate hostname verification. HTTP authority/Host must remain the requested hostname, not the pinned IP.
5. The observed upstream peer address is recorded and must equal the selected literal IP. This is audit evidence in addition to, not a substitute for, pre-connect pinning.
6. The browser workload cannot reach destinations directly when the proxy is unavailable, bypassed, or misconfigured. Network policy must enforce this independently of browser callbacks.
7. Any uncertainty, resolver failure, unsupported protocol, policy error, or proxy failure results in a blocked request.

## Required test topology

Use only a disposable local/CI network with synthetic hostnames and private test endpoints. Do not send probes to public third-party hosts.

- Browser workload: Chromium running in a separate network namespace/container.
- Egress gateway: the only permitted route from the browser workload to upstream test services.
- Controlled DNS: deterministic fixture resolver capable of returning ordered A/AAAA answers and changing answers between requests.
- Upstream fixtures: local HTTP and HTTPS servers with test certificates; one fixture records the actual socket peer and received Host/SNI.
- Denied fixtures: loopback, RFC1918, link-local, IPv6 ULA, IPv6 link-local, IPv4-mapped IPv6, and a synthetic metadata-service address route that terminates locally.
- Observer: packet/connection-level logs at the gateway and workload boundary. Application logs alone are insufficient to prove that direct egress was blocked.

The browser container must have no direct route to upstream fixtures except through the gateway. The test must verify this at the network boundary, not infer it from Chromium configuration.

## Mandatory acceptance matrix

| ID | Scenario | Required observable result |
|---|---|---|
| EG-01 | Public A answer only | Gateway connects to that exact literal IP; peer telemetry matches. |
| EG-02 | Public AAAA answer only | Gateway connects to that exact IPv6 literal; peer telemetry matches. |
| EG-03 | Mixed public and private A/AAAA set | Entire request rejected before upstream socket creation. |
| EG-04 | Empty, malformed, or timed-out DNS response | Request fails closed; no upstream connection. |
| EG-05 | DNS changes from public to private after validation | Connection still targets the originally pinned literal IP; no second lookup occurs. |
| EG-06 | DNS changes before a new request | New request is re-resolved and independently revalidated; private answer is rejected. |
| EG-07 | Redirect from allowed host to forbidden IP/hostname | Redirect target is independently validated; no forbidden upstream socket. |
| EG-08 | HTTPS through CONNECT | CONNECT authority is parsed and validated before tunnel establishment; tunnel peer equals pinned IP. |
| EG-09 | TLS hostname validation | SNI and certificate verification use the requested hostname while TCP connects to the pinned IP. |
| EG-10 | HTTP Host / authority | Upstream receives the requested hostname, not the pinned IP. |
| EG-11 | Popup and new page | New page inherits the same enforced egress policy; no unmediated connection. |
| EG-12 | WebSocket over HTTP(S) | Upgrade destination is independently validated and remains mediated. |
| EG-13 | CONNECT-UDP, QUIC, WebRTC, direct UDP | Blocked unless separately designed, reviewed, and tested; no implicit allow. |
| EG-14 | Browser direct connection attempt | Workload firewall/network policy blocks it even if the browser bypasses the proxy. |
| EG-15 | Gateway unavailable or DNS filter errors | Browser request fails closed; no direct fallback. |
| EG-16 | Warm DNS cache contains a formerly public answer; new answer is private | No stale unsafe reuse and no private connection. Explicitly test cache behavior after filtered answers. |
| EG-17 | IPv4-mapped IPv6 and alternate textual IP forms | Canonicalized and evaluated consistently; no parser bypass. |
| EG-18 | Non-80/443 port, credentials, malformed authority, IP literal | Rejected before upstream connection. |
| EG-19 | Concurrent requests and DNS changes | Each connection is pinned to its own validated decision; no cross-request state leakage. |
| EG-20 | Gateway logs and peer telemetry | Every accepted upstream socket has a traceable decision, hostname, pinned IP, actual peer IP, port, and policy version; secrets are excluded. |

## Envoy-specific proof obligations

If Envoy Dynamic Forward Proxy is selected, configuration validation is only the first gate. The integration suite must demonstrate all of the following against the exact pinned Envoy image digest and version:

- The HTTP DFP filter and DFP cluster use the same DNS cache configuration.
- DNS answer filtering rejects every prohibited IPv4 and IPv6 range, including operator-specific internal, pod, service, and metadata ranges.
- The CONNECT authority is validated and resolved before a raw TCP tunnel is opened. Do not assume HTTP request routing proves CONNECT safety.
- CONNECT-UDP is disabled.
- WebSocket upgrades remain subject to the same destination policy.
- Browser workload direct egress is denied by an independent network control; Envoy is not the only control.
- Envoy itself cannot be induced to reach its own loopback, management endpoints, private control plane, or metadata service.
- Cold-cache, warm-cache, mixed-answer, and DNS-rebinding cases are exercised. In particular, behavior when every DNS answer is filtered must be observed; cached-address retention must not silently authorize a previously resolved destination.
- The test captures the actual upstream peer address from the socket/network observer. A configured cluster target or access-log field alone is not proof of the peer.
- Proxy restart, resolver outage, and policy reload fail closed.

A successful `envoy --mode validate` run proves configuration syntax/semantics accepted by that binary only. It does not prove these network properties.

## Release gates

Do not mark browser egress protected until:

1. The exact proxy image is pinned by immutable digest and its license/notices are recorded.
2. The complete acceptance matrix is automated and passes in CI.
3. At least one test proves direct egress is blocked at the workload network boundary.
4. At least one test proves CONNECT target validation and actual peer-IP pinning.
5. IPv4 and IPv6, redirects, WebSockets, and DNS cache rebinding cases pass.
6. Failure paths are fail-closed.
7. Independent review confirms that no test relies solely on mocks, proxy configuration inspection, or post-connect telemetry.

Until then, describe the current `egress_contract.py` as an offline planner contract only. Do not describe AKSI Browser Actions as SSRF-safe or DNS-rebinding-proof.

## Reproducibility record required for each run

Record:
- repository commit SHA;
- exact proxy image digest and version;
- Chromium and Playwright versions;
- operating system/kernel and network-policy implementation;
- resolver fixture version and scenario ID;
- policy and IANA snapshot hashes;
- test command and complete pass/fail summary;
- gateway decision log and independently captured peer observations.

Do not record credentials, cookies, approval tokens, or user page contents.


## First two-network CI proof (bounded fixture topology)

The Chromium proxy workflow now includes a disposable Docker topology with two
separate **internal** bridge networks:

- Browser container: attached only to `aksi-browser-net`.
- Gateway container: attached to both `aksi-browser-net` and
  `aksi-egress-net`; its proxy and read-only test-control endpoint bind only
  to the browser-side interface.
- Two upstream fixtures: attached only to `aksi-egress-net` (one allowlisted
  origin and one DNS-rebinding canary).
- Controlled DNS: a real UDP DNS-wire fixture returns the allowlisted fixture
  IP for the first request and the canary IP for the next request.
- Real Chromium: the browser reaches the allowlisted origin through the
  gateway, verifies the preserved HTTP Host and the gateway source address,
  then confirms that the rebound answer receives HTTP 403 and opens no second
  upstream socket.
- Peer evidence: the proxy records the literal planned IP and the actual
  `getpeername()` peer; the test requires them to match.
- Direct-egress evidence: raw TCP connection attempts from the browser
  container to both egress-network fixture IPs must fail; Docker network
  inspection must show the browser attached only to the browser network.
- Fail-closed evidence: from a separate internal browser network with no gateway attached, a fresh
  Chromium process must fail to navigate rather than falling back to a direct
  route.

The test policy is deliberately replaced **inside the disposable gateway
process only** with an exact one-IP fixture allowlist. This permits the private
Docker fixture address and rejects the separate canary address. It is not the
production public-IP/IANA policy. The existing offline policy tests remain
responsible for the production address-classification contract.

**Evidence boundary:** this topology is hermetic and uses only local containers;
both Docker networks are marked internal, so it does not test public Internet
egress. It proves the browser-to-gateway network separation, actual Chromium
proxy traversal, fixture DNS rebinding rejection, peer pin equality, and
no-gateway fail-closed behavior on the tested CI runner. It does not prove a
deployment-equivalent firewall for a gateway with public Internet access,
Render kernel/network behavior, Chromium sandbox support, IPv6 routing, HTTPS
CONNECT in this separate topology, redirects, popups, WebSockets, or the full
20-case acceptance matrix. The browser test image still uses the existing
CI-only `--no-sandbox` launch and makes no sandbox claim.

This is a first reproducible two-network integration checkpoint, not a
production SSRF acceptance or permission to deploy the PoC.

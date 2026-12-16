# DNS rebinding model 0.1

This is an **offline contract model**, not an egress proxy and not a network security test.

It makes one required connector invariant executable:

1. Obtain the complete A/AAAA answer set from the controlled resolver.
2. Validate the entire set using the existing fail-closed address policy.
3. Choose a deterministic literal IP from that validated set.
4. Dial that literal IP directly. Do not pass the hostname to a second resolver.
5. For HTTPS, retain the original normalized hostname only for TLS SNI and HTTP authority.
6. Compare the observed TCP peer IP with the pinned IP as an audit check.

The model rejects mixed public/private answers, empty answers, invalid hosts, and ports other than 80/443. It deliberately performs no DNS lookup, socket operation, HTTP request, or external probe.

## What the tests establish

The unit tests establish that the pure planner rejects unsafe answer sets and that a plan retains a literal IP even if a later synthetic DNS snapshot changes. They also test a peer-IP comparison helper. The test-only `ScriptedResolver` fixture now supplies successive complete synthetic A+AAAA answer sets: tests verify that a new request obtains a fresh set, a public-to-private change is rejected, mixed A/AAAA answers fail as a whole, and an allowed dual-stack set is retained.

## What the tests do not establish

These tests use a deterministic in-memory resolver fixture; they do **not** send DNS wire queries or validate a DNS server, resolver cache, TTL, CNAME processing, or actual Chromium-to-resolver integration. They **do not** demonstrate that Chromium, Envoy, a proxy, or a host network actually follows this contract. The peer comparison is post-connect detection and cannot undo a connection that already escaped. A real connector must pin the literal IP before opening the socket, while preserving TLS SNI/HTTP Host, and network policy must prevent direct browser egress.

A narrow local UDP DNS-wire + Chromium proxy test has now been added. The proxy itself sends real A and AAAA DNS datagrams to a controlled loopback DNS server for each HTTP request. The first scripted A answer is 127.0.0.1 (permitted only by the fixture's exact test allowlist); the next is 10.0.0.7 and is rejected before the proxy opens an upstream connection. A third mixed answer set containing A=127.0.0.1 and AAAA=fd00::7 is also rejected as a whole. The test asserts that only the first request reaches the local upstream. This validates the fixture's DNS protocol exchange and per-request re-resolution, not the OS resolver used by Chromium.

A broader integration test remains required for:
- actual Chromium through the chosen proxy;
- actual resolver answer changes between validation and connection, including TTL/cache/CNAME and concurrent DNS races;
- redirects, CONNECT, WebSockets, IPv4/IPv6 and literal IP URLs;
- direct egress denial at the workload/network boundary;
- production-grade resolver authenticity, DNSSEC policy, and cache isolation;
- proxy outage and fail-closed behavior.

Run:

```sh
python -m unittest tests.test_egress_contract -v
```

No external hosts are contacted. Test addresses are synthetic inputs only.

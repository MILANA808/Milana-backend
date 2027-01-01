"""Real Chromium test across separate browser and egress Docker networks."""
from __future__ import annotations

import argparse
import errno
import json
import os
import socket
import time
import urllib.request

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

PROXY = os.environ.get("AKSI_GATEWAY_PROXY", "http://172.30.240.2:3128")
CONTROL = os.environ.get("AKSI_GATEWAY_CONTROL", "http://172.30.240.2:3129")
UPSTREAM_IP = os.environ.get("AKSI_UPSTREAM_IP", "172.30.241.10")
REBOUND_IP = os.environ.get("AKSI_REBOUND_IP", "172.30.241.11")
URL = "http://fixture.aksi.test/"


def _control_json(path):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(CONTROL + path, timeout=3) as response:
        return json.loads(response.read().decode("utf-8"))


def _wait_for_gateway():
    last_error = None
    for _ in range(30):
        try:
            return _control_json("/health")
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"
            time.sleep(1)
    raise RuntimeError(f"gateway control endpoint did not become ready: {last_error}")


def _direct_connect_must_fail(address):
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(2)
    try:
        try:
            sock.connect((address, 80))
        except OSError as exc:
            print(f"DIRECT_BROWSER_EGRESS_BLOCKED ip={address} errno={exc.errno}")
            return
        raise AssertionError(f"browser container unexpectedly connected directly to {address}:80")
    finally:
        sock.close()


def _navigate():
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            proxy={"server": PROXY, "bypass": ""},
            args=[
                "--no-sandbox",
                "--disable-quic",
                "--dns-prefetch-disable",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--proxy-bypass-list=<-loopback>",
            ],
        )
        try:
            context = browser.new_context()
            try:
                page = context.new_page()
                page.route(
                    "**/*",
                    lambda route: (
                        route.continue_()
                        if route.request.is_navigation_request()
                        else route.abort()
                    ),
                )
                response = page.goto(
                    URL,
                    wait_until="domcontentloaded",
                    timeout=15000,
                )
                if response is None:
                    raise AssertionError("Chromium navigation returned no response")
                body = page.locator("body").inner_text(timeout=5000)
                return response.status, body
            finally:
                context.close()
        finally:
            browser.close()


def run_gateway_down():
    _direct_connect_must_fail(UPSTREAM_IP)
    try:
        _navigate()
    except PlaywrightError as exc:
        print(f"GATEWAY_DOWN_FAIL_CLOSED error={type(exc).__name__}")
        return
    raise AssertionError("Chromium unexpectedly completed navigation with the gateway stopped")


def run_two_network_contract():
    _wait_for_gateway()
    status, body = _navigate()
    if status != 200:
        raise AssertionError(f"allowlisted fixture request returned HTTP {status}: {body}")
    payload = json.loads(body)
    if payload.get("label") != "allowed":
        raise AssertionError(f"unexpected upstream fixture response: {payload}")
    if payload.get("host") != "fixture.aksi.test":
        raise AssertionError(f"HTTP Host header was not preserved: {payload}")
    if payload.get("peer_ip") != "172.30.241.2":
        raise AssertionError(f"upstream did not observe the gateway egress interface: {payload}")

    state = _control_json("/state")
    observations = state["observations"]
    if len(observations) != 1:
        raise AssertionError(f"expected one accepted upstream socket, observed {observations}")
    observation = observations[0]
    if observation.get("connect_ip") != UPSTREAM_IP:
        raise AssertionError(f"connector did not use the approved literal IP: {observation}")
    if observation.get("actual_peer_ip") != UPSTREAM_IP:
        raise AssertionError(f"actual TCP peer differs from pinned IP: {observation}")
    if observation.get("peer_matches_plan") is not True:
        raise AssertionError(f"peer/pin equality was not verified: {observation}")

    # The browser has only the internal browser network. These raw socket
    # attempts bypass Chromium and the proxy entirely.
    _direct_connect_must_fail(UPSTREAM_IP)
    _direct_connect_must_fail(REBOUND_IP)

    # A second fresh Chromium process triggers the scripted DNS rebinding
    # answer. The gateway must reject the canary before opening a socket.
    rebound_status, rebound_body = _navigate()
    if rebound_status != 403 or "blocked by pinned egress proxy" not in rebound_body:
        raise AssertionError(
            f"rebound answer was not rejected with HTTP 403: status={rebound_status}, body={rebound_body!r}"
        )

    final_state = _control_json("/state")
    if len(final_state["dns_queries"]) < 4:
        raise AssertionError(f"expected A+AAAA DNS wire queries for both attempts: {final_state}")
    if len(final_state["observations"]) != 1:
        raise AssertionError(
            f"rebinding attempt unexpectedly opened an upstream socket: {final_state['observations']}"
        )
    print(
        "TWO_NETWORK_PASS "
        + json.dumps({
            "first_status": status,
            "rebound_status": rebound_status,
            "pinned_peer": observation["actual_peer_ip"],
            "browser_direct_egress": "blocked",
            "gateway_down_test": "separate workflow step",
            "dns_queries": len(final_state["dns_queries"]),
            "accepted_upstream_sockets": len(final_state["observations"]),
        }, sort_keys=True),
        flush=True,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway-down", action="store_true")
    args = parser.parse_args()
    if args.gateway_down:
        run_gateway_down()
    else:
        run_two_network_contract()

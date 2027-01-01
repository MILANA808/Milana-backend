"""Verify Chromium fails closed when its browser-to-gateway network path is removed."""
from __future__ import annotations

import os
import socket

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import sync_playwright

PROXY = os.environ.get("AKSI_GATEWAY_PROXY", "http://172.30.240.2:3128")
UPSTREAM_IP = os.environ.get("AKSI_UPSTREAM_IP", "172.30.241.10")
URL = "http://fixture.aksi.test/"


def _must_not_connect(host, port):
    try:
        with socket.create_connection((host, port), timeout=2):
            raise AssertionError(f"unexpected direct TCP connection to {host}:{port}")
    except OSError as exc:
        print(f"NETWORK_PATH_BLOCKED target={host}:{port} errno={exc.errno}", flush=True)


def main():
    # These raw sockets bypass Chromium and its configured proxy entirely.
    _must_not_connect(UPSTREAM_IP, 80)
    proxy_host, proxy_port = PROXY.removeprefix("http://").rsplit(":", 1)
    _must_not_connect(proxy_host, int(proxy_port))

    # Ensure the browser itself starts successfully. Only the navigation error
    # is accepted as the expected fail-closed outcome.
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
                try:
                    page.goto(URL, wait_until="domcontentloaded", timeout=7000)
                except PlaywrightError as exc:
                    print(
                        f"GATEWAY_PATH_DOWN_FAIL_CLOSED navigation_error={type(exc).__name__}",
                        flush=True,
                    )
                else:
                    raise AssertionError(
                        "Chromium completed navigation although the gateway was stopped"
                    )
            finally:
                context.close()
        finally:
            browser.close()


if __name__ == "__main__":
    main()

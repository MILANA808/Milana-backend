"""Shared Chromium launcher enforcing the pinned loopback egress proxy."""
from __future__ import annotations

from typing import Any, Callable

from app.pinned_egress_proxy import PinnedEgressProxy

try:
    from playwright.async_api import async_playwright
except ImportError:
    async_playwright = None


async def launch_pinned_browser(
    *,
    headless: bool = True,
    route_handler: Callable[..., Any] | None = None,
    proxy_factory: Callable[[], PinnedEgressProxy] = PinnedEgressProxy,
) -> dict[str, Any]:
    """Launch Chromium with proxy bypass disabled and deterministic UDP paths off."""
    if async_playwright is None:
        raise RuntimeError("Playwright is not installed")
    proxy = proxy_factory().start()
    playwright = None
    try:
        playwright = await async_playwright().start()
        browser = await playwright.chromium.launch(
            headless=headless,
            proxy={"server": proxy.url, "bypass": ""},
            args=[
                "--no-sandbox",
                "--disable-quic",
                "--dns-prefetch-disable",
                "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                "--proxy-bypass-list=<-loopback>",
            ],
        )
        # Keep Chromium's normal certificate and hostname validation enabled.
        # Tests that use a disposable self-signed fixture must opt in on their
        # own isolated BrowserContext rather than weakening the shared launcher.
        context = await browser.new_context()
        page = await context.new_page()
        if route_handler is not None:
            await page.route("**/*", route_handler)
        return {
            "pw": playwright,
            "browser": browser,
            "context": context,
            "page": page,
            "proxy": proxy,
        }
    except Exception:
        if playwright is not None:
            await playwright.stop()
        proxy.close()
        raise

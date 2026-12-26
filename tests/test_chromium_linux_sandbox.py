"""Disposable proof that Chromium can launch as non-root with its Linux sandbox enabled.

This test intentionally does not use --no-sandbox. It is a compatibility probe,
not proof of production isolation or SSRF protection.
"""
from __future__ import annotations

import os
import pwd
import sys

from playwright.sync_api import sync_playwright


def main() -> int:
    if os.geteuid() == 0:
        raise AssertionError("Chromium sandbox probe must run as a non-root user")

    user = pwd.getpwuid(os.geteuid())
    if user.pw_uid != 10001:
        raise AssertionError(f"unexpected runtime uid: {user.pw_uid}")

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True,
            # Playwright's Chromium defaults include --no-sandbox. Remove that
            # one default explicitly; do not weaken other default arguments.
            ignore_default_args=["--no-sandbox"],
            args=["--disable-quic"],
        )
        try:
            page = browser.new_page()
            page.goto("chrome://sandbox", wait_until="domcontentloaded")
            report = page.locator("body").inner_text(timeout=10000)
            print("CHROMIUM_SANDBOX_REPORT_BEGIN")
            print(report)
            print("CHROMIUM_SANDBOX_REPORT_END")

            normalized = " ".join(report.lower().split())
            if "seccomp-bpf sandbox" not in normalized:
                raise AssertionError("Chromium sandbox diagnostics did not report Seccomp-BPF")
            if "yes" not in normalized:
                raise AssertionError("Chromium sandbox diagnostics did not report an enabled sandbox")
        finally:
            browser.close()

    print("PASS: non-root Chromium launched without --no-sandbox; chrome://sandbox reports sandbox enabled")
    return 0


if __name__ == "__main__":
    sys.exit(main())

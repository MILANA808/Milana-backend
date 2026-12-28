"""Disposable proof that Chromium can launch as non-root with its Linux sandbox enabled.

This test intentionally does not use --no-sandbox. It is a compatibility probe,
not proof of production isolation or SSRF protection.
"""
from __future__ import annotations

import os
import pwd
import subprocess
import sys

from playwright.sync_api import sync_playwright


def main() -> int:
    if os.geteuid() == 0:
        raise AssertionError("Chromium sandbox probe must run as a non-root user")

    user = pwd.getpwuid(os.geteuid())
    if user.pw_uid != 10001:
        raise AssertionError(f"unexpected runtime uid: {user.pw_uid}")

    # Read-only runtime diagnostics; absence is reported, not treated as proof.
    for path in (
        "/proc/sys/kernel/unprivileged_userns_clone",
        "/proc/sys/kernel/apparmor_restrict_unprivileged_userns",
        "/proc/sys/user/max_user_namespaces",
    ):
        try:
            with open(path, encoding="ascii") as f:
                print(f"RUNTIME_DIAGNOSTIC {path}={f.read().strip()}", flush=True)
        except OSError as exc:
            print(f"RUNTIME_DIAGNOSTIC {path}: {type(exc).__name__}", flush=True)
    with open("/proc/self/status", encoding="ascii") as f:
        for line in f:
            if line.startswith(("NoNewPrivs:", "Seccomp:", "CapEff:")):
                print("RUNTIME_DIAGNOSTIC", line.strip(), flush=True)

    try:
        with open("/proc/self/attr/current", encoding="ascii") as f:
            print("RUNTIME_DIAGNOSTIC apparmor_profile=" + f.read().strip(), flush=True)
    except OSError as exc:
        print(f"RUNTIME_DIAGNOSTIC apparmor_profile: {type(exc).__name__}", flush=True)

    # Probe CLONE_NEWUSER in a child to avoid changing this process namespace.
    probe = "import ctypes, errno; libc=ctypes.CDLL(None, use_errno=True); r=libc.unshare(0x10000000); e=ctypes.get_errno(); print('USERNS_PROBE=allowed' if r == 0 else 'USERNS_PROBE=denied errno=%d (%s)' % (e, errno.errorcode.get(e, 'UNKNOWN')))"
    result = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False)
    print("RUNTIME_DIAGNOSTIC", result.stdout.strip(), flush=True)
    if result.stderr.strip():
        print("RUNTIME_DIAGNOSTIC userns_stderr=" + result.stderr.strip(), flush=True)
    if result.returncode != 0:
        print(f"RUNTIME_DIAGNOSTIC userns_probe_exit={result.returncode}", flush=True)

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

            # Check the value of the specific diagnostic row, not an unrelated
            # "Yes" elsewhere in the report. Fail closed on unknown formats.
            import re
            match = re.search(r"(?im)^\s*Seccomp-BPF sandbox\s*[:\t ]+\s*(Yes|No)\s*$", report)
            if not match or match.group(1).lower() != "yes":
                raise AssertionError("Seccomp-BPF sandbox is not explicitly enabled")
        finally:
            browser.close()

    print("PASS: non-root Chromium launched without --no-sandbox; chrome://sandbox reports sandbox enabled")
    return 0


if __name__ == "__main__":
    sys.exit(main())

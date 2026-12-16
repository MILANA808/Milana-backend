"""Live end-to-end test of the two separate AKSI World browser contexts.

Runs a real local Uvicorn/FastAPI server, real SQLite authentication/task stores,
the actual frontend pages from the companion repository, and two independent
Chromium BrowserContexts. No API routes are mocked. The only test fixture is a
local page served by this test's static HTTP server.
"""
from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

import httpx
import uvicorn
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from playwright.sync_api import sync_playwright

FRONTEND_ORIGIN = "http://127.0.0.1:4173"
BACKEND_ORIGIN = "http://127.0.0.1:8000"
TASK_ID = "task-live-two-party-browser-e2e"
OWNER_NAME = "aksi-live-owner"
REVIEWER_NAME = "aksi-live-reviewer"
PASSWORD = "live-e2e-password-2026"
FIXTURE_STATE = {"label": "Pay", "context": "Checkout", "clicks": 0}
FIXTURE_LOCK = threading.Lock()


class FrontendHandler(SimpleHTTPRequestHandler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/__aksi_test_target__":
            body = b"""<!doctype html><html><body>
              <main id="checkout"><h1 id="context">Checkout</h1>
              <button id="pay" type="button" onclick="fetch('/__aksi_click__',{method:'POST'})">Pay</button>
              </main>
              <script>
                setInterval(async () => {
                  try {
                    const state = await (await fetch('/__aksi_test_state__', {cache:'no-store'})).json();
                    const button = document.querySelector('#pay');
                    const heading = document.querySelector('#context');
                    if (button && button.textContent !== state.label) button.textContent = state.label;
                    if (heading && heading.textContent !== state.context) heading.textContent = state.context;
                  } catch (_) {}
                }, 40);
              </script>
            </body></html>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if path == "/__aksi_test_state__":
            with FIXTURE_LOCK:
                body = json.dumps(FIXTURE_STATE).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        super().do_GET()

    def do_POST(self):
        if urlsplit(self.path).path == "/__aksi_click__":
            with FIXTURE_LOCK:
                FIXTURE_STATE["clicks"] += 1
            body = b'{"ok":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        self.send_error(404)

    def log_message(self, *_args):
        pass


def wait_until(predicate, message: str, timeout: float = 10.0):
    deadline = time.monotonic() + timeout
    last_error = None
    while time.monotonic() < deadline:
        try:
            if predicate():
                return
        except Exception as exc:  # noqa: BLE001 - retry transient startup/UI states
            last_error = exc
        time.sleep(0.05)
    raise AssertionError(message) from last_error


def main():
    frontend = Path(os.environ.get("AKSI_FRONTEND_DIR", "frontend")).resolve()
    if not (frontend / "world" / "index.html").is_file():
        raise SystemExit("Companion frontend checkout is missing world/index.html")
    if not (frontend / "world" / "approver.html").is_file():
        raise SystemExit("Companion frontend checkout is missing world/approver.html")

    with TemporaryDirectory(prefix="aksi-live-browser-e2e-") as temp_dir:
        temp = Path(temp_dir)
        with FIXTURE_LOCK:
            FIXTURE_STATE.update({"label": "Pay", "context": "Checkout", "clicks": 0})
        os.environ["AKSI_SQLITE"] = str(temp / "auth.sqlite3")
        os.environ["AKSI_TASK_DB"] = str(temp / "tasks.sqlite3")
        os.environ["AKSI_CORS_ORIGINS"] = FRONTEND_ORIGIN

        from app import db_sqlite
        import app.task_store as task_store
        import app.api.browser_agent as browser_agent
        from app.api_phase1 import router as auth_router
        from app.api.core import router as core_router

        db_sqlite.init_db()
        task_store.init()
        owner_user = db_sqlite.register_user(OWNER_NAME, PASSWORD)
        reviewer_user = db_sqlite.register_user(REVIEWER_NAME, PASSWORD)
        now = datetime.now(timezone.utc).isoformat()
        task_store.save({
            "id": TASK_ID,
            "owner_id": owner_user["id"],
            "created_at": now,
            "updated_at": now,
            "status": "RUNNING",
            "goal": "Local two-party browser approval integration test",
            "permissions": {"browser_actions": True},
            "approvals": [],
        })

        # The production URL guard remains active except for this exact local
        # fixture origin/path set. The test browser cannot navigate to the public
        # internet through this exception.
        original_safe_url = browser_agent._safe_public_url
        allowed_fixture_paths = {
            "/__aksi_test_target__",
            "/__aksi_test_state__",
            "/__aksi_click__",
        }

        def safe_local_fixture_only(url: str) -> str:
            parsed = urlsplit(url)
            if (
                parsed.scheme == "http"
                and parsed.hostname == "127.0.0.1"
                and parsed.port == 4173
                and parsed.path in allowed_fixture_paths
                and not parsed.username
                and not parsed.password
            ):
                return url
            return original_safe_url(url)

        browser_agent._safe_public_url = safe_local_fixture_only

        api = FastAPI(title="AKSI live browser E2E")
        api.add_middleware(
            CORSMiddleware,
            allow_origins=[FRONTEND_ORIGIN],
            allow_credentials=False,
            allow_methods=["*"],
            allow_headers=["*"],
        )
        api.include_router(auth_router)
        api.include_router(core_router)
        api.include_router(browser_agent.router)

        uvicorn_server = uvicorn.Server(
            uvicorn.Config(api, host="127.0.0.1", port=8000, log_level="error")
        )
        api_thread = threading.Thread(target=uvicorn_server.run, daemon=True)
        static_server = ThreadingHTTPServer(
            ("127.0.0.1", 4173),
            partial(FrontendHandler, directory=str(frontend)),
        )
        static_thread = threading.Thread(target=static_server.serve_forever, daemon=True)
        api_thread.start()
        static_thread.start()

        try:
            wait_until(
                lambda: httpx.get(BACKEND_ORIGIN + "/api/core/runtime", timeout=1).status_code == 200,
                "Live FastAPI server did not become ready",
            )
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True)
                owner_context = browser.new_context()
                reviewer_context = browser.new_context()
                try:
                    owner_context.add_init_script(
                        "window.AKSI_TASK_ID = " + json.dumps(TASK_ID) + ";"
                    )
                    owner = owner_context.new_page()
                    reviewer = reviewer_context.new_page()

                    owner.goto(FRONTEND_ORIGIN + "/world/", wait_until="domcontentloaded")
                    owner.locator("#backend").fill(BACKEND_ORIGIN)
                    owner.locator("#ownerUsername").fill(OWNER_NAME)
                    owner.locator("#ownerPassword").fill(PASSWORD)
                    owner.locator("#ownerLogin").click()
                    owner.wait_for_function(
                        "() => window.AKSI_AUTH && window.AKSI_AUTH.owner && window.AKSI_AUTH.owner.user.id"
                    )
                    owner_token = owner.evaluate("window.AKSI_AUTH.owner.token")
                    assert owner.evaluate("Object.keys(window.AKSI_AUTH).join(',')") == "owner"

                    owner.locator("#browserActions").check()
                    owner.locator("#browserUrl").fill(FRONTEND_ORIGIN + "/__aksi_test_target__")
                    with owner.expect_response(
                        lambda response: response.url.endswith("/api/agent/browser/sessions")
                        and response.request.method == "POST"
                    ) as session_response, owner.expect_response(
                        lambda response: "/api/agent/browser/sessions/" in response.url
                        and response.url.endswith("/navigate")
                        and response.request.method == "POST"
                    ) as navigation_response:
                        owner.locator("#browserStart").click()
                    session_payload = session_response.value.json()
                    session_id = session_payload["session_id"]
                    assert navigation_response.value.status == 200, navigation_response.value.text()
                    owner.wait_for_function(
                        "() => document.querySelector('#browserStatus').textContent.includes('READY')"
                    )

                    reviewer.goto(
                        FRONTEND_ORIGIN + "/world/approver.html",
                        wait_until="domcontentloaded",
                    )
                    assert reviewer.evaluate("typeof window.AKSI_AUTH") == "undefined"
                    reviewer.locator("#backend").fill(BACKEND_ORIGIN)
                    reviewer.locator("#username").fill(REVIEWER_NAME)
                    reviewer.locator("#password").fill(PASSWORD)
                    with reviewer.expect_response(
                        lambda response: response.url == BACKEND_ORIGIN + "/api/login"
                        and response.request.method == "POST"
                    ) as reviewer_login_response:
                        reviewer.locator("#login").click()
                    assert reviewer_login_response.value.status == 200, reviewer_login_response.value.text()
                    reviewer_login = reviewer_login_response.value.json()
                    # Use the ID from the real login response, not UI text parsing.
                    reviewer_id = reviewer_login["user"]["id"]
                    assert reviewer_id
                    reviewer.wait_for_function(
                        "() => document.querySelector('#authStatus').textContent.includes('Вход выполнен:')"
                    )
                    owner.locator("#assignedApproverId").fill(reviewer_id)
                    owner.locator("#browserSelector").fill("#pay")

                    def create_owner_request(previous_id: str | None = None) -> dict:
                        owner.locator("#browserClick").click()
                        owner.wait_for_function(
                            """previousId => {
                              try {
                                const result = JSON.parse(document.querySelector('#browserOut').textContent);
                                return result.status === 'PENDING' && result.approval_id !== previousId;
                              } catch (_) { return false; }
                            }""",
                            arg=previous_id,
                        )
                        return json.loads(owner.locator("#browserOut").inner_text())

                    first = create_owner_request()
                    first_id = first["approval_id"]
                    reviewer.locator("#taskId").fill(TASK_ID)
                    reviewer.locator("#approvalId").fill(first_id)
                    with reviewer.expect_response(
                        lambda response: response.url.endswith(f"/api/core/tasks/{TASK_ID}/approval/{first_id}")
                        and response.request.method == "GET"
                    ) as first_response:
                        reviewer.locator("#load").click()
                    assert first_response.value.status == 200, first_response.value.text()
                    first_record = first_response.value.json()["approval"]
                    assert first_record["id"] == first_id
                    assert first_record["status"] == "PENDING"
                    reviewer.wait_for_function(
                        "(approvalId) => JSON.parse(document.querySelector('#details').textContent).id === approvalId",
                        arg=first_id,
                    )

                    # Owner revokes while still pending. The reviewer must reload
                    # the real server record and cannot grant a revoked request.
                    owner.locator("#cancelApproval").click()
                    owner.wait_for_function(
                        "() => document.querySelector('#approvalDetails').textContent.includes('Нет ожидающих')"
                    )
                    with reviewer.expect_response(
                        lambda response: response.url.endswith(f"/api/core/tasks/{TASK_ID}/approval/{first_id}")
                        and response.request.method == "GET"
                    ) as revoked_response:
                        reviewer.locator("#load").click()
                    assert revoked_response.value.status == 200, revoked_response.value.text()
                    revoked_record = revoked_response.value.json()["approval"]
                    assert revoked_record["status"] == "REVOKED"
                    reviewer.wait_for_function(
                        "() => document.querySelector('#details').textContent.includes('REVOKED')"
                    )
                    assert reviewer.locator("#grant").is_disabled()

                    second = create_owner_request(first_id)
                    second_id = second["approval_id"]
                    reviewer.locator("#approvalId").fill(second_id)
                    with reviewer.expect_response(
                        lambda response: response.url.endswith(f"/api/core/tasks/{TASK_ID}/approval/{second_id}")
                        and response.request.method == "GET"
                    ) as second_response:
                        reviewer.locator("#load").click()
                    assert second_response.value.status == 200, second_response.value.text()
                    second_record = second_response.value.json()["approval"]
                    assert second_record["id"] == second_id
                    assert second_record["status"] == "PENDING"
                    details = second_record
                    reviewer.wait_for_function(
                        "(approvalId) => JSON.parse(document.querySelector('#details').textContent).id === approvalId",
                        arg=second_id,
                    )
                    details = json.loads(reviewer.locator("#details").inner_text())
                    assert details["binding"]["target_intent"]["visible_text"] == "Pay"
                    assert details["binding"]["target_intent_digest"].startswith("sha256:")
                    reviewer.locator("#grant").click()
                    reviewer.wait_for_function(
                        "() => document.querySelector('#token').textContent.includes('aksi-approval-')"
                    )
                    token_text = reviewer.locator("#token").inner_text()
                    approval_token = token_text.splitlines()[-1].strip()
                    owner.locator("#approvalTokenInput").fill(approval_token)

                    click_endpoint = BACKEND_ORIGIN + f"/api/agent/browser/sessions/{session_id}/click"

                    def attempt_owner_execution():
                        with owner.expect_response(
                            lambda response: response.url == click_endpoint
                            and response.request.method == "POST"
                        ) as click_response:
                            owner.locator("#executeApprovedAction").click()
                        owner.wait_for_function(
                            "() => !document.querySelector('#executeApprovedAction').disabled"
                        )
                        return click_response.value

                    def live_browser_text() -> str:
                        response = httpx.get(
                            BACKEND_ORIGIN + f"/api/agent/browser/sessions/{session_id}/read",
                            headers={"Authorization": "Bearer " + owner_token},
                            timeout=5,
                        )
                        assert response.status_code == 200, response.text
                        return response.json()["text"]

                    # Change URL through the live Browser Actions navigate route.
                    changed_url = BACKEND_ORIGIN + f"/api/agent/browser/sessions/{session_id}/navigate"
                    nav = httpx.post(
                        changed_url,
                        headers={"Authorization": "Bearer " + owner_token},
                        json={"url": FRONTEND_ORIGIN + "/__aksi_test_target__?changed=1"},
                        timeout=10,
                    )
                    assert nav.status_code == 200, nav.text
                    changed_url_execution = attempt_owner_execution()
                    assert changed_url_execution.status == 403, changed_url_execution.text()
                    nav_back = httpx.post(
                        changed_url,
                        headers={"Authorization": "Bearer " + owner_token},
                        json={"url": FRONTEND_ORIGIN + "/__aksi_test_target__"},
                        timeout=10,
                    )
                    assert nav_back.status_code == 200, nav_back.text

                    # Change surrounding visible context while preserving the
                    # button's text and selector; the context digest must reject it.
                    with FIXTURE_LOCK:
                        FIXTURE_STATE["context"] = "Invoice details"
                    wait_until(
                        lambda: "Invoice details" in live_browser_text(),
                        "Target ancestor context did not update in Chromium",
                    )
                    context_execution = attempt_owner_execution()
                    assert context_execution.status == 403, context_execution.text()
                    with FIXTURE_LOCK:
                        FIXTURE_STATE["context"] = "Checkout"
                    wait_until(
                        lambda: "Checkout" in live_browser_text(),
                        "Target ancestor context did not restore in Chromium",
                    )

                    # Change the visible button label in the actual remote Chromium
                    # page via the local fixture server; the same selector must fail.
                    with FIXTURE_LOCK:
                        FIXTURE_STATE["label"] = "Transfer"
                    wait_until(
                        lambda: "Transfer" in live_browser_text(),
                        "Visible button label did not update in Chromium",
                    )
                    text_execution = attempt_owner_execution()
                    assert text_execution.status == 403, text_execution.text()
                    with FIXTURE_LOCK:
                        FIXTURE_STATE["label"] = "Pay"
                    wait_until(
                        lambda: "Pay" in live_browser_text(),
                        "Visible button label did not restore in Chromium",
                    )

                    # Fire two genuinely concurrent requests against the live
                    # FastAPI endpoint with the same one-time token.
                    statuses = owner.evaluate(
                        """async ({url, token, selector}) => {
                          const send = () => fetch(url, {
                            method: 'POST',
                            headers: {
                              'Content-Type': 'application/json',
                              'Authorization': 'Bearer ' + window.AKSI_AUTH.owner.token
                            },
                            body: JSON.stringify({selector, approval_token: token})
                          });
                          const results = await Promise.all([send(), send()]);
                          return results.map(response => response.status).sort((a,b) => a-b);
                        }""",
                        {
                            "url": BACKEND_ORIGIN + f"/api/agent/browser/sessions/{session_id}/click",
                            "token": approval_token,
                            "selector": "#pay",
                        },
                    )
                    assert statuses == [200, 403], statuses
                    wait_until(
                        lambda: httpx.get(FRONTEND_ORIGIN + "/__aksi_test_state__", timeout=2).json()["clicks"] == 1,
                        "The live browser target was not clicked exactly once",
                    )
                    with reviewer.expect_response(
                        lambda response: response.url.endswith(f"/api/core/tasks/{TASK_ID}/approval/{second_id}")
                        and response.request.method == "GET"
                    ) as consumed_response:
                        reviewer.locator("#load").click()
                    assert consumed_response.value.status == 200, consumed_response.value.text()
                    final_record = consumed_response.value.json()["approval"]
                    assert final_record["status"] == "CONSUMED"
                    reviewer.wait_for_function(
                        "(approvalId) => JSON.parse(document.querySelector('#details').textContent).id === approvalId && JSON.parse(document.querySelector('#details').textContent).status === 'CONSUMED'",
                        arg=second_id,
                    )
                    print(
                        "PASS: two isolated Chromium contexts + live FastAPI/SQLite auth and approvals; "
                        "pending revocation; URL, ancestor-context and visible-label tamper rejection; concurrent duplicate "
                        "requests yielded one 200, one 403, and exactly one real click."
                    )
                    owner.locator("#browserClose").click()
                    owner.wait_for_function(
                        "() => document.querySelector('#browserStatus').textContent.includes('браузер закрыт')"
                    )
                finally:
                    owner_context.close()
                    reviewer_context.close()
                    browser.close()
        finally:
            uvicorn_server.should_exit = True
            static_server.shutdown()
            static_server.server_close()
            api_thread.join(timeout=10)
            static_thread.join(timeout=5)


if __name__ == "__main__":
    main()

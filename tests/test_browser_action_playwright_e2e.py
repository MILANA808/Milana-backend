"""Real Chromium E2E for the two-party Browser Actions approval flow.

This test creates the browser session through the real FastAPI route. It therefore
covers Playwright launch, BrowserContext creation, service-worker policy,
context-wide request interception, session ownership, and approval execution.
Authentication uses isolated test-only bearer identities.
"""
import asyncio
import os
from datetime import datetime, timezone

import httpx
import pytest
from fastapi import FastAPI

import app.api.browser_agent as browser_agent
import app.api.core as core
import app.task_store as task_store
from app import db_sqlite


async def _run_browser_approval_e2e(monkeypatch, tmp_path):
    monkeypatch.setattr(task_store, "DB_PATH", tmp_path / "playwright-browser.sqlite3")
    monkeypatch.setattr(db_sqlite, "DB_PATH", str(tmp_path / "playwright-auth.sqlite3"))
    task_store.init()
    db_sqlite.init_db()

    owner_user = db_sqlite.register_user("owner-e2e", "owner-e2e-password")
    reviewer_user = db_sqlite.register_user("reviewer-e2e", "reviewer-e2e-password")
    attacker_user = db_sqlite.register_user("attacker-e2e", "attacker-e2e-password")
    tokens = {
        "owner-test-token": owner_user["id"],
        "reviewer-test-token": reviewer_user["id"],
        "attacker-test-token": attacker_user["id"],
    }
    expires_at = datetime.now(timezone.utc).timestamp() + 3600
    for token, user_id in tokens.items():
        db_sqlite.create_session(user_id, token, expires_at)

    now = datetime.now(timezone.utc).isoformat()
    task_id = "task-playwright-browser"
    task_store.save({
        "id": task_id,
        "owner_id": owner_user["id"],
        "created_at": now,
        "updated_at": now,
        "status": "RUNNING",
        "permissions": {"browser_actions": True},
        "approvals": [],
    })

    app = FastAPI()
    app.include_router(core.router)
    app.include_router(browser_agent.router)

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        owner = {"Authorization": "Bearer owner-test-token"}
        reviewer = {"Authorization": "Bearer reviewer-test-token"}
        attacker = {"Authorization": "Bearer attacker-test-token"}
        session_id = None
        base = None
        try:
            created = await client.post(
                "/api/agent/browser/sessions",
                headers=owner,
                json={"browser_actions": True, "headless": True, "task_id": task_id},
            )
            assert created.status_code == 200, created.text
            session_id = created.json()["session_id"]
            base = f"/api/agent/browser/sessions/{session_id}"
            session = browser_agent._SESSIONS[session_id]
            page = session["page"]
            # This page-level fixture route serves a local deterministic target page;
            # it does not mock any FastAPI endpoint or approval response.
            await page.route(
                "https://aksi-e2e.invalid/**",
                lambda route: route.fulfill(
                    status=200,
                    content_type="text/html",
                    body="""<!doctype html><html><body>
                    <main id="checkout"><button id="pay" onclick="window.clickCount += 1; document.querySelector('#status').textContent='clicked'">Pay</button>
                    <button id="delete">Delete</button><output id="status">waiting</output>
                    <script>window.clickCount = 0;</script></main></body></html>""",
                ),
            )
            await page.goto("https://aksi-e2e.invalid/checkout")

            requested = await client.post(
                f"{base}/approval",
                headers=owner,
                json={
                    "action": "browser.click",
                    "selector": "#pay",
                    "approver_id": reviewer_user["id"],
                },
            )
            assert requested.status_code == 200, requested.text
            approval_id = requested.json()["approval"]["id"]

            # Reviewer can independently fetch the persisted exact binding in
            # their own authenticated session; requester and attacker cannot.
            reviewer_view = await client.get(
                f"/api/core/tasks/{task_id}/approval/{approval_id}",
                headers=reviewer,
            )
            assert reviewer_view.status_code == 200, reviewer_view.text
            assert reviewer_view.json()["approval"]["binding"] == requested.json()["binding"]
            assert "token" not in reviewer_view.json()["approval"]
            assert "token_hash" not in reviewer_view.json()["approval"]

            owner_view = await client.get(
                f"/api/core/tasks/{task_id}/approval/{approval_id}",
                headers=owner,
            )
            assert owner_view.status_code == 404, owner_view.text

            attacker_view = await client.get(
                f"/api/core/tasks/{task_id}/approval/{approval_id}",
                headers=attacker,
            )
            assert attacker_view.status_code == 404, attacker_view.text

            attacker_grant = await client.post(
                f"/api/core/tasks/{task_id}/approval/{approval_id}/grant",
                headers=attacker,
            )
            assert attacker_grant.status_code == 403, attacker_grant.text

            granted = await client.post(
                f"/api/core/tasks/{task_id}/approval/{approval_id}/grant",
                headers=reviewer,
            )
            assert granted.status_code == 200, granted.text
            token = granted.json()["token"]

            tampered = await client.post(
                f"{base}/click",
                headers=owner,
                json={"selector": "#delete", "approval_token": token},
            )
            assert tampered.status_code == 403, tampered.text
            assert await page.locator("#status").inner_text() == "waiting"

            # A URL change after reviewer consent invalidates the approval.
            await page.evaluate("history.pushState({}, '', '/changed-checkout')")
            changed_url = await client.post(
                f"{base}/click",
                headers=owner,
                json={"selector": "#pay", "approval_token": token},
            )
            assert changed_url.status_code == 403, changed_url.text
            await page.evaluate("history.replaceState({}, '', '/checkout')")

            # A visible-label change with the same selector also invalidates it.
            await page.locator("#pay").evaluate("(el) => { el.textContent = 'Transfer'; }")
            changed_text = await client.post(
                f"{base}/click",
                headers=owner,
                json={"selector": "#pay", "approval_token": token},
            )
            assert changed_text.status_code == 403, changed_text.text
            assert await page.locator("#status").inner_text() == "waiting"
            await page.locator("#pay").evaluate("(el) => { el.textContent = 'Pay'; }")

            executed = await client.post(
                f"{base}/click",
                headers=owner,
                json={"selector": "#pay", "approval_token": token},
            )
            assert executed.status_code == 200, executed.text
            assert await page.locator("#status").inner_text() == "clicked"
            assert await page.evaluate("window.clickCount") == 1

            replay = await client.post(
                f"{base}/click",
                headers=owner,
                json={"selector": "#pay", "approval_token": token},
            )
            assert replay.status_code == 403, replay.text
            assert await page.locator("#status").inner_text() == "clicked"

            # A separately granted approval must stop working immediately
            # after the task owner revokes it, even before browser execution.
            second_requested = await client.post(
                f"{base}/approval",
                headers=owner,
                json={
                    "action": "browser.click",
                    "selector": "#pay",
                    "approver_id": reviewer_user["id"],
                },
            )
            assert second_requested.status_code == 200, second_requested.text
            second_approval_id = second_requested.json()["approval"]["id"]
            second_granted = await client.post(
                f"/api/core/tasks/{task_id}/approval/{second_approval_id}/grant",
                headers=reviewer,
            )
            assert second_granted.status_code == 200, second_granted.text
            revoked = await client.post(
                f"/api/core/tasks/{task_id}/approval/{second_approval_id}/revoke",
                headers=owner,
            )
            assert revoked.status_code == 200, revoked.text
            revoked_execution = await client.post(
                f"{base}/click",
                headers=owner,
                json={
                    "selector": "#pay",
                    "approval_token": second_granted.json()["token"],
                },
            )
            assert revoked_execution.status_code == 403, revoked_execution.text
            assert await page.locator("#status").inner_text() == "clicked"

            # Two simultaneous requests with one freshly granted token must
            # produce exactly one click and one rejected replay.
            third_requested = await client.post(
                f"{base}/approval",
                headers=owner,
                json={
                    "action": "browser.click",
                    "selector": "#pay",
                    "approver_id": reviewer_user["id"],
                },
            )
            assert third_requested.status_code == 200, third_requested.text
            third_approval_id = third_requested.json()["approval"]["id"]
            third_granted = await client.post(
                f"/api/core/tasks/{task_id}/approval/{third_approval_id}/grant",
                headers=reviewer,
            )
            assert third_granted.status_code == 200, third_granted.text
            concurrent_token = third_granted.json()["token"]
            concurrent = await asyncio.gather(
                client.post(
                    f"{base}/click", headers=owner,
                    json={"selector": "#pay", "approval_token": concurrent_token},
                ),
                client.post(
                    f"{base}/click", headers=owner,
                    json={"selector": "#pay", "approval_token": concurrent_token},
                ),
            )
            assert sorted(response.status_code for response in concurrent) == [200, 403]
            assert await page.evaluate("window.clickCount") == 2
        finally:
            if session_id and session_id in browser_agent._SESSIONS:
                closed = await client.delete(base, headers=owner)
                assert closed.status_code == 200, closed.text


@pytest.mark.skipif(
    os.getenv("AKSI_RUN_CHROMIUM_E2E") != "1",
    reason="Run only in the dedicated Chromium E2E workflow",
)
def test_two_party_browser_approval_in_real_chromium(monkeypatch, tmp_path):
    asyncio.run(_run_browser_approval_e2e(monkeypatch, tmp_path))

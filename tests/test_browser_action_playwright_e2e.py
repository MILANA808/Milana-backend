"""Real Chromium E2E for the two-party Browser Actions approval flow.

This test uses a real Playwright page and real FastAPI routes. Authentication is
isolated with test-only bearer identities; no production credentials are used.
"""
import asyncio
import os

import pytest
from datetime import datetime, timezone

import httpx
from fastapi import FastAPI, Header, HTTPException
from playwright.async_api import async_playwright

import app.api.browser_agent as browser_agent
import app.api.core as core
import app.task_store as task_store


async def _run_browser_approval_e2e(monkeypatch, tmp_path):
    monkeypatch.setattr(task_store, "DB_PATH", tmp_path / "playwright-browser.sqlite3")
    task_store.init()
    now = datetime.now(timezone.utc).isoformat()
    task_store.save({
        "id": "task-playwright-browser",
        "owner_id": "owner",
        "created_at": now,
        "updated_at": now,
        "status": "RUNNING",
        "permissions": {"browser_actions": True},
        "approvals": [],
    })

    identities = {
        "owner-test-token": "owner",
        "reviewer-test-token": "reviewer",
        "attacker-test-token": "attacker",
    }

    async def resolve_identity(authorization: str | None = Header(None)):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "Authentication required")
        user_id = identities.get(authorization[7:])
        if not user_id:
            raise HTTPException(401, "Invalid or expired session")
        return user_id

    app = FastAPI()
    app.include_router(core.router)
    app.include_router(browser_agent.router)
    app.dependency_overrides[core.require_user] = resolve_identity
    app.dependency_overrides[browser_agent.require_user] = resolve_identity

    async with async_playwright() as playwright:
        browser = await playwright.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content("""
          <!doctype html>
          <html><body>
            <button id="pay" onclick="document.querySelector('#status').textContent='clicked'">Pay</button>
            <button id="delete" onclick="document.querySelector('#status').textContent='deleted'">Delete</button>
            <output id="status">waiting</output>
          </body></html>
        """)

        monkeypatch.setattr(browser_agent, "_SESSIONS", {
            "playwright-e2e-session": {
                "page": page,
                "task_id": "task-playwright-browser",
                "owner_id": "owner",
                "action_lock": asyncio.Lock(),
            }
        })

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            owner = {"Authorization": "Bearer owner-test-token"}
            reviewer = {"Authorization": "Bearer reviewer-test-token"}
            attacker = {"Authorization": "Bearer attacker-test-token"}
            base = "/api/agent/browser/sessions/playwright-e2e-session"

            requested = await client.post(
                f"{base}/approval",
                headers=owner,
                json={
                    "action": "browser.click",
                    "selector": "#pay",
                    "approver_id": "reviewer",
                },
            )
            assert requested.status_code == 200, requested.text
            approval_id = requested.json()["approval"]["id"]

            attacker_grant = await client.post(
                f"/api/core/tasks/task-playwright-browser/approval/{approval_id}/grant",
                headers=attacker,
            )
            assert attacker_grant.status_code == 403, attacker_grant.text

            granted = await client.post(
                f"/api/core/tasks/task-playwright-browser/approval/{approval_id}/grant",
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

            executed = await client.post(
                f"{base}/click",
                headers=owner,
                json={"selector": "#pay", "approval_token": token},
            )
            assert executed.status_code == 200, executed.text
            assert await page.locator("#status").inner_text() == "clicked"

            replay = await client.post(
                f"{base}/click",
                headers=owner,
                json={"selector": "#pay", "approval_token": token},
            )
            assert replay.status_code == 403, replay.text
            assert await page.locator("#status").inner_text() == "clicked"

        await browser.close()


@pytest.mark.skipif(
    os.getenv("AKSI_RUN_CHROMIUM_E2E") != "1",
    reason="Run only in the dedicated Chromium E2E workflow",
)
def test_two_party_browser_approval_in_real_chromium(monkeypatch, tmp_path):
    asyncio.run(_run_browser_approval_e2e(monkeypatch, tmp_path))

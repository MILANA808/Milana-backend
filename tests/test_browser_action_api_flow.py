from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient

import app.api.browser_agent as browser_agent
import app.api.core as core
import app.task_store as task_store


class FakePage:
    url = "https://example.com/checkout"

    def __init__(self):
        self.clicked = []
        self.intent = {
            "tag": "button",
            "id": "pay",
            "role": "",
            "type": "",
            "name": "",
            "aria_label": "",
            "aria_disabled": "",
            "aria_controls": "",
            "aria_expanded": "",
            "aria_pressed": "",
            "title": "",
            "placeholder": "",
            "href": "",
            "form_action": "",
            "form_method": "",
            "form_target": "",
            "disabled": False,
            "checked": None,
            "selected": None,
            "visible_text": "Pay",
            "value": "",
            "visible": True,
            "ancestors": [{"tag": "form", "id": "checkout", "role": "", "aria_label": "",
                           "action": "", "method": "", "text": "Pay", "child_index": 0}],
        }

    def locator(self, selector):
        page = self

        class Locator:
            @property
            def first(self):
                return self

            async def evaluate(self, expression, expected=None):
                if expected is None:
                    return dict(page.intent)
                if expected != page.intent:
                    raise RuntimeError("target intent changed")
                page.clicked.append((selector, "atomic-intent-click"))
                return True

        return Locator()

    async def title(self):
        return "Checkout"


def test_two_party_browser_approval_api_flow(monkeypatch, tmp_path):
    monkeypatch.setattr(task_store, "DB_PATH", tmp_path / "api-browser.sqlite3")
    task_store.init()
    task_store.save({
        "id": "task-api-browser",
        "owner_id": "owner",
        "created_at": "2026-12-16T00:00:00+00:00",
        "updated_at": "2026-12-16T00:00:00+00:00",
        "status": "RUNNING",
        "permissions": {"browser_actions": True},
        "approvals": [],
    })

    page = FakePage()
    monkeypatch.setattr(browser_agent, "_SESSIONS", {
        "api-session": {
            "page": page,
            "task_id": "task-api-browser",
            "owner_id": "owner",
            "action_lock": __import__("asyncio").Lock(),
        }
    })

    identities = {
        "owner-token": "owner",
        "reviewer-token": "reviewer",
        "attacker-token": "attacker",
    }

    def resolve_identity(authorization):
        if not authorization or not authorization.startswith("Bearer "):
            raise HTTPException(401, "Authentication required")
        user_id = identities.get(authorization[7:])
        if not user_id:
            raise HTTPException(401, "Invalid or expired session")
        return user_id

    monkeypatch.setattr(core, "require_user", resolve_identity)

    def browser_identity(authorization: str | None = Header(None)):
        return resolve_identity(authorization)

    app = FastAPI()
    app.include_router(core.router)
    app.include_router(browser_agent.router)
    app.dependency_overrides[browser_agent.require_user] = browser_identity

    with TestClient(app) as client:
        request = client.post(
            "/api/agent/browser/sessions/api-session/approval",
            headers={"Authorization": "Bearer owner-token"},
            json={
                "action": "browser.click",
                "selector": "#pay",
                "approver_id": "reviewer",
            },
        )
        assert request.status_code == 200, request.text
        approval_id = request.json()["approval"]["id"]
        binding = request.json()["binding"]
        assert binding["version"] == 2
        assert binding["task_id"] == "task-api-browser"
        assert binding["session_id"] == "api-session"
        assert binding["page_url"] == "https://example.com/checkout"
        assert binding["action"] == "browser.click"
        assert binding["selector"] == "#pay"
        assert binding["text"] is None
        assert binding["submit"] is False
        assert binding["target_intent"]["visible_text"] == "Pay"
        assert binding["target_intent"]["ancestors"][0]["id"] == "checkout"
        assert binding["target_intent_digest"].startswith("sha256:")
        assert len(binding["target_intent_digest"]) == 71

        # The designated approver can independently retrieve the persisted
        # server binding without access to the requester's browser session.
        review = client.get(
            f"/api/core/tasks/task-api-browser/approval/{approval_id}",
            headers={"Authorization": "Bearer reviewer-token"},
        )
        assert review.status_code == 200, review.text
        review_record = review.json()["approval"]
        assert review_record["binding"] == request.json()["binding"]
        assert "token" not in review_record
        assert "token_hash" not in review_record

        owner_review = client.get(
            f"/api/core/tasks/task-api-browser/approval/{approval_id}",
            headers={"Authorization": "Bearer owner-token"},
        )
        assert owner_review.status_code == 404, owner_review.text
        attacker_review = client.get(
            f"/api/core/tasks/task-api-browser/approval/{approval_id}",
            headers={"Authorization": "Bearer attacker-token"},
        )
        assert attacker_review.status_code == 404, attacker_review.text

        denied = client.post(
            f"/api/core/tasks/task-api-browser/approval/{approval_id}/grant",
            headers={"Authorization": "Bearer attacker-token"},
        )
        assert denied.status_code == 403, denied.text

        granted = client.post(
            f"/api/core/tasks/task-api-browser/approval/{approval_id}/grant",
            headers={"Authorization": "Bearer reviewer-token"},
        )
        assert granted.status_code == 200, granted.text
        token = granted.json()["token"]

        # A navigation after approval changes the bound page URL. The same
        # token must not authorize the formerly approved selector on a new page.
        page.url = "https://example.com/changed-destination"
        changed_page = client.post(
            "/api/agent/browser/sessions/api-session/click",
            headers={"Authorization": "Bearer owner-token"},
            json={"selector": "#pay", "approval_token": token},
        )
        assert changed_page.status_code == 403, changed_page.text
        assert page.clicked == []
        page.url = "https://example.com/checkout"

        mismatched = client.post(
            "/api/agent/browser/sessions/api-session/click",
            headers={"Authorization": "Bearer owner-token"},
            json={"selector": "#delete", "approval_token": token},
        )
        assert mismatched.status_code == 403, mismatched.text
        assert page.clicked == []

        # Same selector and URL are insufficient: visible button text is part
        # of the approved target intent and must be unchanged at execution.
        page.intent["visible_text"] = "Transfer"
        changed_text = client.post(
            "/api/agent/browser/sessions/api-session/click",
            headers={"Authorization": "Bearer owner-token"},
            json={"selector": "#pay", "approval_token": token},
        )
        assert changed_text.status_code == 403, changed_text.text
        assert page.clicked == []
        page.intent["visible_text"] = "Pay"

        executed = client.post(
            "/api/agent/browser/sessions/api-session/click",
            headers={"Authorization": "Bearer owner-token"},
            json={"selector": "#pay", "approval_token": token},
        )
        assert executed.status_code == 200, executed.text
        assert page.clicked and page.clicked[0][0] == "#pay"

        replay = client.post(
            "/api/agent/browser/sessions/api-session/click",
            headers={"Authorization": "Bearer owner-token"},
            json={"selector": "#pay", "approval_token": token},
        )
        assert replay.status_code == 403, replay.text
        assert len(page.clicked) == 1

        # A fresh grant can be revoked by the task owner before execution.
        second_request = client.post(
            "/api/agent/browser/sessions/api-session/approval",
            headers={"Authorization": "Bearer owner-token"},
            json={
                "action": "browser.click",
                "selector": "#pay",
                "approver_id": "reviewer",
            },
        )
        assert second_request.status_code == 200, second_request.text
        second_approval_id = second_request.json()["approval"]["id"]
        second_grant = client.post(
            f"/api/core/tasks/task-api-browser/approval/{second_approval_id}/grant",
            headers={"Authorization": "Bearer reviewer-token"},
        )
        assert second_grant.status_code == 200, second_grant.text
        attacker_revoke = client.post(
            f"/api/core/tasks/task-api-browser/approval/{second_approval_id}/revoke",
            headers={"Authorization": "Bearer attacker-token"},
        )
        # Ownership failures intentionally conceal task existence with 404.
        assert attacker_revoke.status_code == 404, attacker_revoke.text
        revoked = client.post(
            f"/api/core/tasks/task-api-browser/approval/{second_approval_id}/revoke",
            headers={"Authorization": "Bearer owner-token"},
        )
        assert revoked.status_code == 200, revoked.text
        revoked_use = client.post(
            "/api/agent/browser/sessions/api-session/click",
            headers={"Authorization": "Bearer owner-token"},
            json={"selector": "#pay", "approval_token": second_grant.json()["token"]},
        )
        assert revoked_use.status_code == 403, revoked_use.text
        assert len(page.clicked) == 1

        # Two simultaneous HTTP requests carrying the same one-time token
        # must result in exactly one browser action.
        third_request = client.post(
            "/api/agent/browser/sessions/api-session/approval",
            headers={"Authorization": "Bearer owner-token"},
            json={
                "action": "browser.click",
                "selector": "#pay",
                "approver_id": "reviewer",
            },
        )
        assert third_request.status_code == 200, third_request.text
        third_approval_id = third_request.json()["approval"]["id"]
        third_grant = client.post(
            f"/api/core/tasks/task-api-browser/approval/{third_approval_id}/grant",
            headers={"Authorization": "Bearer reviewer-token"},
        )
        assert third_grant.status_code == 200, third_grant.text
        concurrent_token = third_grant.json()["token"]

        barrier = Barrier(2)

        def execute_same_token():
            barrier.wait(timeout=5)
            return client.post(
                "/api/agent/browser/sessions/api-session/click",
                headers={"Authorization": "Bearer owner-token"},
                json={"selector": "#pay", "approval_token": concurrent_token},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            concurrent_results = list(pool.map(lambda _: execute_same_token(), range(2)))

        assert sorted(response.status_code for response in concurrent_results) == [200, 403]
        assert len(page.clicked) == 2, "one concurrent token must produce exactly one click"

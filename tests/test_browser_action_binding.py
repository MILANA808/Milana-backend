import asyncio

import pytest
from fastapi import HTTPException

import app.approval as approval
import app.api.browser_agent as browser_agent
import app.task_store as task_store


class FakePage:
    def __init__(self):
        self.url = "https://example.com/checkout"
        self.clicked = []
        self.filled = []
        self.pressed = []
        self.intent = {
            "tag": "button", "id": "pay", "role": "", "type": "", "name": "",
            "aria_label": "", "aria_disabled": "", "aria_controls": "",
            "aria_expanded": "", "aria_pressed": "", "title": "",
            "placeholder": "", "href": "", "form_action": "",
            "form_method": "", "form_target": "", "disabled": False,
            "checked": None, "selected": None, "visible_text": "Pay",
            "value": "", "visible": True,
            "ancestors": [{"tag": "form", "id": "checkout", "role": "",
                           "aria_label": "", "action": "", "method": "",
                           "text": "Pay", "child_index": 0}],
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
            async def click(self, timeout):
                page.clicked.append((selector, timeout))
            async def fill(self, value, timeout):
                page.filled.append((selector, value, timeout))
            async def press(self, key):
                page.pressed.append((selector, key))
        return Locator()

    async def title(self):
        return "Checkout"


def seed(monkeypatch, tmp_path):
    monkeypatch.setattr(task_store, "DB_PATH", tmp_path / "browser.sqlite3")
    task_store.init()
    task_store.save({
        "id": "task-browser",
        "owner_id": "owner",
        "created_at": "2026-12-16T00:00:00+00:00",
        "updated_at": "2026-12-16T00:00:00+00:00",
        "status": "RUNNING",
        "permissions": {"browser_actions": True},
        "approvals": [],
    })
    page = FakePage()
    monkeypatch.setattr(browser_agent, "_SESSIONS", {
        "session-1": {
            "page": page,
            "task_id": "task-browser",
            "owner_id": "owner",
            "action_lock": asyncio.Lock(),
        }
    })
    return page


def test_browser_routes_register_navigation_and_bound_approval():
    paths = {route.path for route in browser_agent.router.routes}
    assert "/api/agent/browser/sessions/{session_id}/navigate" in paths
    assert "/api/agent/browser/sessions/{session_id}/approval" in paths


def test_click_approval_is_bound_to_session_url_and_selector(monkeypatch, tmp_path):
    page = seed(monkeypatch, tmp_path)
    request = asyncio.run(browser_agent.request_browser_approval(
        "session-1",
        browser_agent.BrowserApprovalRequest(
            action="browser.click", selector="#pay", approver_id="reviewer"
        ),
        user_id="owner",
    ))
    token = asyncio.run(approval.grant_approval(
        "task-browser", request["approval"]["id"], approver_id="reviewer"
    ))

    with pytest.raises(HTTPException) as wrong_selector:
        asyncio.run(browser_agent.click(
            "session-1",
            browser_agent.ClickRequest(selector="#delete", approval_token=token),
            user_id="owner",
        ))
    assert wrong_selector.value.status_code == 403
    assert page.clicked == []

    result = asyncio.run(browser_agent.click(
        "session-1",
        browser_agent.ClickRequest(selector="#pay", approval_token=token),
        user_id="owner",
    ))
    assert result["ok"] is True
    assert page.clicked and page.clicked[0][0] == "#pay"


def test_click_approval_is_invalidated_by_navigation(monkeypatch, tmp_path):
    page = seed(monkeypatch, tmp_path)
    request = asyncio.run(browser_agent.request_browser_approval(
        "session-1",
        browser_agent.BrowserApprovalRequest(
            action="browser.click", selector="#pay", approver_id="reviewer"
        ),
        user_id="owner",
    ))
    token = asyncio.run(approval.grant_approval(
        "task-browser", request["approval"]["id"], approver_id="reviewer"
    ))
    page.url = "https://example.com/another-page"

    with pytest.raises(HTTPException) as changed_page:
        asyncio.run(browser_agent.click(
            "session-1",
            browser_agent.ClickRequest(selector="#pay", approval_token=token),
            user_id="owner",
        ))
    assert changed_page.value.status_code == 403
    assert page.clicked == []


def test_type_approval_binds_exact_text_and_submit_flag(monkeypatch, tmp_path):
    page = seed(monkeypatch, tmp_path)
    request = asyncio.run(browser_agent.request_browser_approval(
        "session-1",
        browser_agent.BrowserApprovalRequest(
            action="browser.type", selector="#amount", text="10", submit=False,
            approver_id="reviewer",
        ),
        user_id="owner",
    ))
    token = asyncio.run(approval.grant_approval(
        "task-browser", request["approval"]["id"], approver_id="reviewer"
    ))

    with pytest.raises(HTTPException) as changed_text:
        asyncio.run(browser_agent.type_text(
            "session-1",
            browser_agent.TypeRequest(
                selector="#amount", text="100000", submit=True, approval_token=token
            ),
            user_id="owner",
        ))
    assert changed_text.value.status_code == 403
    assert page.filled == []
    assert page.pressed == []

    result = asyncio.run(browser_agent.type_text(
        "session-1",
        browser_agent.TypeRequest(
            selector="#amount", text="10", submit=False, approval_token=token
        ),
        user_id="owner",
    ))
    assert result["ok"] is True
    assert page.filled[0][1] == "10"
    assert page.pressed == []


def test_queued_click_is_rejected_if_session_closes_first(monkeypatch, tmp_path):
    page = seed(monkeypatch, tmp_path)
    session = browser_agent._SESSIONS["session-1"]

    class Closer:
        async def close(self):
            return None

        async def stop(self):
            return None

    session.update({"context": Closer(), "browser": Closer(), "pw": Closer()})

    async def scenario():
        request = await browser_agent.request_browser_approval(
            "session-1",
            browser_agent.BrowserApprovalRequest(
                action="browser.click", selector="#pay", approver_id="reviewer"
            ),
            user_id="owner",
        )
        token = await approval.grant_approval(
            "task-browser", request["approval"]["id"], approver_id="reviewer"
        )

        lock = session["action_lock"]
        await lock.acquire()
        close_task = asyncio.create_task(
            browser_agent.close_browser_session("session-1", user_id="owner")
        )
        await asyncio.sleep(0)
        click_task = asyncio.create_task(
            browser_agent.click(
                "session-1",
                browser_agent.ClickRequest(selector="#pay", approval_token=token),
                user_id="owner",
            )
        )
        await asyncio.sleep(0)
        lock.release()

        closed = await close_task
        assert closed == {"ok": True, "status": "CLOSED"}
        with pytest.raises(HTTPException) as stale_action:
            await click_task
        assert stale_action.value.status_code == 410
        assert page.clicked == []
        assert browser_agent._SESSIONS.get("session-1") is None
        # The approval was not consumed by a request queued behind close.
        persisted = task_store.get("task-browser")
        assert persisted["approvals"][0]["status"] == "GRANTED"

    asyncio.run(scenario())


def test_browser_session_blocks_service_workers_and_routes_context(monkeypatch, tmp_path):
    seed(monkeypatch, tmp_path)
    observed = {}

    class FakeContext:
        async def new_page(self):
            return FakePage()

        async def route(self, pattern, handler):
            observed["route"] = (pattern, handler)

        async def close(self):
            return None

    class FakeBrowser:
        async def new_context(self, **kwargs):
            observed["context_options"] = kwargs
            observed["context"] = FakeContext()
            return observed["context"]

        async def close(self):
            return None

    class FakeChromium:
        async def launch(self, headless):
            observed["headless"] = headless
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

        async def stop(self):
            return None

    class FakeManager:
        async def start(self):
            return FakePlaywright()

    monkeypatch.setattr(browser_agent, "async_playwright", lambda: FakeManager())

    result = asyncio.run(browser_agent.create_browser_session(
        browser_agent.BrowserCreate(
            browser_actions=True, headless=True, task_id="task-browser"
        ),
        user_id="owner",
    ))

    assert result["ok"] is True
    assert observed["context_options"] == {"service_workers": "block"}
    assert observed["route"][0] == "**/*"
    assert observed["route"][1] is browser_agent._guard_browser_request
    browser_agent._SESSIONS.pop(result["session_id"], None)

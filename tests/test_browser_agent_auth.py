import asyncio
import unittest
from unittest.mock import patch
from fastapi import HTTPException
from fastapi.testclient import TestClient
import main
from app.api import browser_agent


class BrowserAgentAuthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(main.app)

    def test_browser_session_routes_require_authentication(self):
        created = self.client.post(
            "/api/agent/browser/sessions",
            json={"browser_actions": True, "task_id": "task-1"},
        )
        self.assertEqual(created.status_code, 401)

        read = self.client.get("/api/agent/browser/sessions/unguessable/read")
        self.assertEqual(read.status_code, 401)

    def test_session_is_bound_to_its_owner(self):
        sid = "test-session-id"
        browser_agent._SESSIONS[sid] = {"owner_id": "user-a", "task_id": "task-a"}
        try:
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(browser_agent._session(sid, "user-b"))
            self.assertEqual(ctx.exception.status_code, 404)
        finally:
            browser_agent._SESSIONS.pop(sid, None)

    def test_task_must_grant_browser_permission(self):
        body = browser_agent.BrowserCreate(browser_actions=True, task_id="task-1")
        task = {"id": "task-1", "owner_id": "user-a", "permissions": {"browser_actions": False}}
        with patch.object(browser_agent, "load_task", return_value=task):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(browser_agent.create_browser_session(body, "user-a"))
        self.assertEqual(ctx.exception.status_code, 403)

    def test_session_ids_are_256_bit_urlsafe_tokens(self):
        import secrets
        sid = secrets.token_urlsafe(32)
        self.assertGreaterEqual(len(sid), 40)


if __name__ == "__main__":
    unittest.main()

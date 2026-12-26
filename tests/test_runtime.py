import os
import time

# Keep test state isolated from any developer/deployment database.
os.environ["AKSI_TASK_DB"] = "/tmp/aksi-test-tasks.sqlite3"

from fastapi.testclient import TestClient

from app import task_store
from app.approval import consume_approval
from main import app


def login_test_user(client, prefix="aksi-test"):
    username = f"{prefix}-{time.time_ns()}"
    response = client.post("/api/register", json={"username": username, "password": "test-password-123", "email": ""})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def authenticated_user_id(headers):
    from app import db_sqlite
    token = headers["Authorization"].split(" ", 1)[1]
    return db_sqlite.get_session_user(token)


def wait_for_status(client, task_id, wanted, headers, timeout=5):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        response = client.get(f"/api/agent/tasks/{task_id}", headers=headers)
        assert response.status_code == 200
        last = response.json()["task"]["status"]
        if last in wanted:
            return last
        time.sleep(0.05)
    raise AssertionError(f"status did not reach {wanted}; last={last}")


def test_health_and_core_runtime():
    with TestClient(app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json()["status"] == "healthy"
        runtime = client.get("/api/core/runtime")
        assert runtime.status_code == 200
        body = runtime.json()
        assert body["protocol"] == "AKSI-VAI/1"
        assert body["external_actions"] == "approval_required"
        assert body["chain_of_thought"] == "not_exposed"


def test_task_persists_and_requires_internet_permission():
    task_store.init()
    with TestClient(app) as client:
        owner = login_test_user(client)
        response = client.post("/api/agent/tasks", json={"goal": "Проверить lifecycle runtime", "permissions": {"internet": False, "read_pages": True}}, headers=owner)
        assert response.status_code == 200
        task_id = response.json()["task"]["id"]
        assert wait_for_status(client, task_id, {"NEEDS_PERMISSION"}, owner) == "NEEDS_PERMISSION"
        persisted = task_store.get(task_id)
        assert persisted is not None and persisted["id"] == task_id
        assert any("требуется разрешение" in x["message"] for x in persisted["journal"])


def test_approval_token_is_single_use():
    task_store.init()
    with TestClient(app) as client:
        owner = login_test_user(client, "owner")
        approver = login_test_user(client, "approver")
        response = client.post("/api/agent/tasks", json={"goal": "Проверить approval lifecycle", "permissions": {"internet": False}}, headers=owner)
        task_id = response.json()["task"]["id"]
        wait_for_status(client, task_id, {"NEEDS_PERMISSION"}, owner)
        requested = client.post(f"/api/core/tasks/{task_id}/approval", json={"action": "browser.interact", "reason": "explicit test approval", "approver_id": authenticated_user_id(approver)}, headers=owner)
        assert requested.status_code == 200
        approval_id = requested.json()["approval"]["id"]
        granted = client.post(f"/api/core/tasks/{task_id}/approval/{approval_id}/grant", headers=approver)
        assert granted.status_code == 200
        token = granted.json()["token"]
        consumed = client.post(f"/api/core/tasks/{task_id}/approval/consume", json={"token": token}, headers=owner)
        assert consumed.status_code == 200 and consumed.json()["action"] == "browser.interact"
        replay = client.post(f"/api/core/tasks/{task_id}/approval/consume", json={"token": token}, headers=owner)
        assert replay.status_code == 403
        approvals = client.get(f"/api/core/tasks/{task_id}/approvals", headers=owner)
        assert approvals.status_code == 200 and approvals.json()["approvals"][0]["status"] == "CONSUMED"


def test_browser_approval_is_action_scoped_and_one_time():
    task_store.init()
    with TestClient(app) as client:
        owner = login_test_user(client, "owner")
        approver = login_test_user(client, "approver")
        response = client.post("/api/agent/tasks", json={"goal": "Проверить browser approval", "permissions": {"internet": False}}, headers=owner)
        task_id = response.json()["task"]["id"]
        wait_for_status(client, task_id, {"NEEDS_PERMISSION"}, owner)
        requested = client.post(f"/api/core/tasks/{task_id}/approval", json={"action": "browser.click", "reason": "test click", "approver_id": authenticated_user_id(approver)}, headers=owner)
        approval_id = requested.json()["approval"]["id"]
        token = client.post(f"/api/core/tasks/{task_id}/approval/{approval_id}/grant", headers=approver).json()["token"]
        wrong_action = client.post(f"/api/agent/browser/sessions/not-real/click", json={"selector": "#x", "approval_token": token}, headers=owner)
        assert wrong_action.status_code == 404  # session validation happens before token consumption
        from app.approval import consume_approval
        import asyncio
        try:
            asyncio.run(consume_approval(task_id, token, "browser.type"))
            assert False, "action-mismatched token was accepted"
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 403
        asyncio.run(consume_approval(task_id, token, "browser.click"))
        try:
            asyncio.run(consume_approval(task_id, token, "browser.click"))
            assert False, "replayed token was accepted"
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 403


def test_revoke_invalidates_token():
    task_store.init()
    with TestClient(app) as client:
        owner = login_test_user(client, "owner")
        approver = login_test_user(client, "approver")
        response = client.post("/api/agent/tasks", json={"goal": "Проверить revoke", "permissions": {"internet": False}}, headers=owner)
        task_id = response.json()["task"]["id"]
        wait_for_status(client, task_id, {"NEEDS_PERMISSION"}, owner)
        requested = client.post(f"/api/core/tasks/{task_id}/approval", json={"action": "browser.click", "approver_id": authenticated_user_id(approver)}, headers=owner)
        approval_id = requested.json()["approval"]["id"]
        token = client.post(f"/api/core/tasks/{task_id}/approval/{approval_id}/grant", headers=approver).json()["token"]
        revoked = client.post(f"/api/core/tasks/{task_id}/approval/{approval_id}/revoke", headers=owner)
        assert revoked.status_code == 200
        import asyncio
        try:
            asyncio.run(consume_approval(task_id, token, "browser.click"))
            assert False, "revoked token was accepted"
        except Exception as exc:
            assert getattr(exc, "status_code", None) == 403


def test_task_events_emit_real_sse_line_breaks():
    task_store.init()
    with TestClient(app) as client:
        owner = login_test_user(client, "sse-owner")
        created = client.post("/api/agent/tasks", json={"goal": "Проверить формат SSE", "permissions": {"internet": False}}, headers=owner)
        assert created.status_code == 200
        task_id = created.json()["task"]["id"]
        wait_for_status(client, task_id, {"NEEDS_PERMISSION"}, owner)
        response = client.get(f"/api/core/tasks/{task_id}/events", headers=owner)
        assert response.status_code == 200
        assert "event: state\\n" not in response.text
        assert "event: state\n" in response.text


def test_recovery_marks_interrupted_task():
    task_store.init()
    task_id = "recovery-test"
    task_store.delete(task_id)
    task_store.save({"id": task_id, "created_at": "2026-01-01T00:00:00+00:00", "updated_at": "2026-01-01T00:00:00+00:00", "status": "RESEARCHING", "stop_requested": False, "journal": []})
    recovered = task_store.mark_recoverable()
    assert any(t["id"] == task_id for t in recovered)
    task = task_store.get(task_id)
    assert task["status"] == "RECOVERABLE" and task["stop_requested"] is False
    assert task["journal"][-1]["status"] == "recoverable"


def test_readiness_reports_real_capability_and_signing_state():
    with TestClient(app) as client:
        response = client.get("/ready")
        body = response.json()
        assert response.status_code in (200, 503)
        assert body["ready"] is (response.status_code == 200)
        assert body["status"] == ("ready" if body["ready"] else "not_ready")
        assert isinstance(body["capabilities"], dict)
        assert isinstance(body["reasons"], list)
        assert isinstance(body["warnings"], list)
        if body["signing_key_mode"] in ("ephemeral", "unavailable"):
            assert f"signing_identity_{body['signing_key_mode']}" in body["warnings"]
            assert f"signing_identity_{body['signing_key_mode']}" not in body["reasons"]


def test_inactive_user_session_is_rejected():
    task_store.init()
    from app import db_sqlite as db
    with TestClient(app) as client:
        headers = login_test_user(client, "inactive")
        token = headers["Authorization"].split(" ", 1)[1]
        user_id = db.get_session_user(token)
        assert user_id is not None
        with db.connect() as conn:
            conn.execute("UPDATE users SET is_active=0 WHERE id=?", (user_id,))
        response = client.get("/api/auth/user", headers=headers)
        assert response.status_code == 401
        # Task-scoped auth must reject the same revoked account too.
        protected = client.get("/api/core/runtime", headers=headers)
        assert protected.status_code == 200  # runtime metadata is intentionally public
        created = client.post("/api/agent/tasks", json={"goal": "Проверить inactive user", "permissions": {"internet": False}}, headers=headers)
        assert created.status_code == 401

import inspect

from app.api.route_auth import require_user
from app.api.web_agent import router


def test_task_routes_are_unique_and_require_authenticated_session():
    expected = [
        ("POST", "/api/agent/tasks"),
        ("GET", "/api/agent/tasks"),
        ("GET", "/api/agent/tasks/{task_id}"),
        ("GET", "/api/agent/tasks/{task_id}/sampling"),
        ("POST", "/api/agent/tasks/{task_id}/stop"),
    ]
    for method, path in expected:
        matches = [
            route for route in router.routes
            if route.path == path and method in (route.methods or set())
        ]
        assert len(matches) == 1, f"expected exactly one {method} {path} route"
        parameters = inspect.signature(matches[0].endpoint).parameters
        assert "authorization" in parameters, f"{method} {path} must accept auth header"


def test_task_ownership_check_does_not_expose_other_users_tasks():
    from fastapi import HTTPException
    from app.api.route_auth import require_task_owner
    import pytest

    with pytest.raises(HTTPException) as exc:
        require_task_owner({"id": "task-1", "owner_id": "user-a"}, "user-b")
    assert exc.value.status_code == 404

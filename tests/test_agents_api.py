from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main
from app.api import agents


def setup_function():
    agents._requests.clear()


def test_public_swarm_endpoint_is_rate_limited():
    client = TestClient(main.app)
    fake = {"ok": True, "agents_run": ["guardian"], "summary": "safe test result"}

    with patch.object(agents, "run_swarm", new=AsyncMock(return_value=fake)) as swarm:
        for _ in range(agents._RATE_LIMIT):
            response = client.post("/api/agents/swarm", json={"task": "Explain safe systems"})
            assert response.status_code == 200
        limited = client.post("/api/agents/swarm", json={"task": "Explain safe systems"})

    assert limited.status_code == 429
    assert limited.headers["retry-after"] == "60"
    assert swarm.await_count == agents._RATE_LIMIT


def test_agent_list_is_rate_limited_too():
    client = TestClient(main.app)

    for _ in range(agents._RATE_LIMIT):
        response = client.get("/api/agents")
        assert response.status_code == 200

    limited = client.get("/api/agents")
    assert limited.status_code == 429


def test_agent_tasks_and_context_are_bounded():
    client = TestClient(main.app)

    too_long = client.post("/api/agents/swarm", json={"task": "x" * 4001})
    too_short = client.post("/api/agents/swarm", json={"task": "no"})

    assert too_long.status_code == 422
    assert too_short.status_code == 422


def test_agent_run_rejects_unknown_specialist():
    client = TestClient(main.app)
    response = client.post(
        "/api/agents/run",
        json={"agent": "unknown", "task": "Explain safe systems"},
    )
    assert response.status_code == 422

from fastapi.testclient import TestClient

import main
from app.api import a2a


def _request(text, request_id="req-1"):
    return {
        "jsonrpc": "2.0",
        "id": request_id,
        "method": "SendMessage",
        "params": {
            "message": {
                "messageId": "client-message-1",
                "role": "ROLE_USER",
                "parts": [{"text": text, "mediaType": "text/plain"}],
            }
        },
    }


def test_a2a_agent_card_is_discoverable_and_declares_v1():
    response = TestClient(main.app).get("/.well-known/agent-card.json")
    assert response.status_code == 200
    card = response.json()
    assert card["name"] == "AKSI"
    assert card["supportedInterfaces"][0]["protocolBinding"] == "JSONRPC"
    assert card["supportedInterfaces"][0]["protocolVersion"] == "1.0"
    assert card["supportedInterfaces"][0]["url"].endswith("/a2a")
    assert card["capabilities"]["streaming"] is False
    assert "securitySchemes" not in card


def test_a2a_send_message_returns_v1_agent_message(monkeypatch):
    async def fake_swarm(text):
        assert text == "Explain safe systems design"
        return {
            "ok": True,
            "summary": "A concise offline response.",
            "agents_run": ["guardian", "analyst"],
            "digest": "abc123",
            "digest_alg": "SHA-256 (non-authenticating)",
        }

    monkeypatch.setattr(a2a, "run_swarm", fake_swarm)
    a2a._requests.clear()
    response = TestClient(main.app).post("/a2a", json=_request("Explain safe systems design"))
    assert response.status_code == 200
    body = response.json()
    assert body["jsonrpc"] == "2.0"
    assert body["id"] == "req-1"
    message = body["result"]["message"]
    assert message["role"] == "ROLE_AGENT"
    assert message["contextId"]
    assert message["parts"][0]["text"] == "A concise offline response."
    assert message["metadata"]["paid_models"] is False
    assert message["metadata"]["side_effects"] is False


def test_a2a_arithmetic_uses_bounded_local_calculator(monkeypatch):
    async def forbidden_swarm(_text):
        raise AssertionError("arithmetic must not invoke the agent swarm")

    monkeypatch.setattr(a2a, "run_swarm", forbidden_swarm)
    a2a._requests.clear()
    response = TestClient(main.app).post("/a2a", json=_request("(125 * 8) / 5"))
    assert response.status_code == 200
    message = response.json()["result"]["message"]
    assert message["parts"][0]["text"] == "Результат: 200.0"
    assert message["metadata"]["engine"] == "AKSI bounded arithmetic"


def test_a2a_rejects_unknown_methods_and_non_text_parts():
    client = TestClient(main.app)
    unknown = _request("hello")
    unknown["method"] = "DeleteEverything"
    assert client.post("/a2a", json=unknown).json()["error"]["code"] == -32601

    invalid = _request("hello")
    invalid["params"]["message"]["parts"] = [{"data": {"unsafe": True}}]
    assert client.post("/a2a", json=invalid).json()["error"]["code"] == -32602


def test_a2a_requires_valid_jsonrpc_and_user_role():
    client = TestClient(main.app)
    invalid = _request("hello")
    invalid["jsonrpc"] = "1.0"
    assert client.post("/a2a", json=invalid).json()["error"]["code"] == -32600

    invalid = _request("hello")
    invalid["params"]["message"]["role"] = "ROLE_AGENT"
    assert client.post("/a2a", json=invalid).json()["error"]["code"] == -32602


def test_a2a_rate_limit_is_bounded():
    client = TestClient(main.app)
    a2a._requests.clear()
    for _ in range(a2a._RATE_LIMIT):
        response = client.post("/a2a", json=_request("1 + 1"))
        assert response.status_code == 200
    limited = client.post("/a2a", json=_request("1 + 1"))
    assert limited.status_code == 429
    assert limited.json()["error"]["code"] == -32005


def test_a2a_rejects_malformed_and_oversized_bodies():
    client = TestClient(main.app)
    malformed = client.post("/a2a", content="{", headers={"content-type": "application/json"})
    assert malformed.json()["error"]["code"] == -32700

    oversized = client.post(
        "/a2a",
        content="x" * (a2a._MAX_BODY_BYTES + 1),
        headers={"content-type": "application/json"},
    )
    assert oversized.status_code == 413
    assert oversized.json()["error"]["code"] == -32600

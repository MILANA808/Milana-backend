import unittest
from unittest.mock import AsyncMock, patch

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


class A2AProtocolTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        a2a._requests.clear()

    def test_agent_card_is_discoverable_and_declares_v1(self):
        response = self.client.get("/.well-known/agent-card.json")
        self.assertEqual(response.status_code, 200)
        card = response.json()
        self.assertEqual(card["name"], "AKSI")
        self.assertEqual(card["supportedInterfaces"][0]["protocolBinding"], "JSONRPC")
        self.assertEqual(card["supportedInterfaces"][0]["protocolVersion"], "1.0")
        self.assertTrue(card["supportedInterfaces"][0]["url"].endswith("/a2a"))
        self.assertFalse(card["capabilities"]["streaming"])
        self.assertNotIn("securitySchemes", card)

    def test_send_message_returns_v1_agent_message(self):
        fake = {
            "ok": True,
            "summary": "A concise offline response.",
            "agents_run": ["guardian", "analyst"],
            "digest": "abc123",
            "digest_alg": "SHA-256 (non-authenticating)",
        }
        with patch.object(a2a, "run_swarm", new=AsyncMock(return_value=fake)) as swarm:
            response = self.client.post("/a2a", json=_request("Explain safe systems design"))
        swarm.assert_awaited_once_with("Explain safe systems design")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["jsonrpc"], "2.0")
        self.assertEqual(body["id"], "req-1")
        message = body["result"]["message"]
        self.assertEqual(message["role"], "ROLE_AGENT")
        self.assertTrue(message["contextId"])
        self.assertEqual(message["parts"][0]["text"], "A concise offline response.")
        self.assertFalse(message["metadata"]["paid_models"])
        self.assertFalse(message["metadata"]["side_effects"])

    def test_arithmetic_uses_bounded_local_calculator(self):
        with patch.object(a2a, "run_swarm", new=AsyncMock(side_effect=AssertionError("swarm must not run"))):
            response = self.client.post("/a2a", json=_request("(125 * 8) / 5"))
        self.assertEqual(response.status_code, 200)
        message = response.json()["result"]["message"]
        self.assertEqual(message["parts"][0]["text"], "Результат: 200.0")
        self.assertEqual(message["metadata"]["engine"], "AKSI bounded arithmetic")

    def test_rejects_unknown_methods_and_non_text_parts(self):
        unknown = _request("hello")
        unknown["method"] = "DeleteEverything"
        self.assertEqual(self.client.post("/a2a", json=unknown).json()["error"]["code"], -32601)

        invalid = _request("hello")
        invalid["params"]["message"]["parts"] = [{"data": {"unsafe": True}}]
        self.assertEqual(self.client.post("/a2a", json=invalid).json()["error"]["code"], -32602)

    def test_requires_valid_jsonrpc_and_user_role(self):
        invalid = _request("hello")
        invalid["jsonrpc"] = "1.0"
        self.assertEqual(self.client.post("/a2a", json=invalid).json()["error"]["code"], -32600)

        invalid = _request("hello")
        invalid["params"]["message"]["role"] = "ROLE_AGENT"
        self.assertEqual(self.client.post("/a2a", json=invalid).json()["error"]["code"], -32602)

    def test_rate_limit_is_bounded(self):
        for _ in range(a2a._RATE_LIMIT):
            response = self.client.post("/a2a", json=_request("1 + 1"))
            self.assertEqual(response.status_code, 200)
        limited = self.client.post("/a2a", json=_request("1 + 1"))
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.json()["error"]["code"], -32005)

    def test_rejects_malformed_and_oversized_bodies(self):
        malformed = self.client.post("/a2a", content="{", headers={"content-type": "application/json"})
        self.assertEqual(malformed.json()["error"]["code"], -32700)

        oversized = self.client.post(
            "/a2a",
            content="x" * (a2a._MAX_BODY_BYTES + 1),
            headers={"content-type": "application/json"},
        )
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(oversized.json()["error"]["code"], -32600)


if __name__ == "__main__":
    unittest.main()

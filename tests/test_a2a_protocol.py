import asyncio
import json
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

    def post(self, payload, **kwargs):
        headers = {"A2A-Version": "1.0"}
        headers.update(kwargs.pop("headers", {}))
        return self.client.post("/a2a", json=payload, headers=headers, **kwargs)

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
            "summary": "A concise local response.",
            "agents_run": ["guardian", "analyst"],
            "digest": "abc123",
            "digest_alg": "SHA-256 (non-authenticating)",
        }
        with patch.object(a2a, "run_swarm", new=AsyncMock(return_value=fake)) as swarm:
            response = self.post(_request("Explain safe systems design"))
        swarm.assert_awaited_once_with("Explain safe systems design")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["jsonrpc"], "2.0")
        self.assertEqual(body["id"], "req-1")
        message = body["result"]["message"]
        self.assertEqual(message["role"], "ROLE_AGENT")
        self.assertTrue(message["contextId"])
        self.assertEqual(message["parts"][0]["text"], "A concise local response.")
        self.assertFalse(message["metadata"]["paid_models"])
        self.assertFalse(message["metadata"]["side_effects"])

    def test_arithmetic_uses_bounded_local_calculator(self):
        with patch.object(a2a, "run_swarm", new=AsyncMock(side_effect=AssertionError("swarm must not run"))):
            response = self.post(_request("(125 * 8) / 5"))
        self.assertEqual(response.status_code, 200)
        message = response.json()["result"]["message"]
        self.assertEqual(message["parts"][0]["text"], "Результат: 200.0")
        self.assertEqual(message["metadata"]["engine"], "AKSI bounded arithmetic")

    def test_rejects_unknown_methods_and_non_text_parts(self):
        unknown = _request("hello")
        unknown["method"] = "DeleteEverything"
        self.assertEqual(self.post(unknown).json()["error"]["code"], -32601)

        invalid = _request("hello")
        invalid["params"]["message"]["parts"] = [{"data": {"unsafe": True}}]
        self.assertEqual(self.post(invalid).json()["error"]["code"], -32602)

    def test_requires_valid_jsonrpc_and_user_role(self):
        invalid = _request("hello")
        invalid["jsonrpc"] = "1.0"
        self.assertEqual(self.post(invalid).json()["error"]["code"], -32600)

        invalid = _request("hello")
        invalid["params"]["message"]["role"] = "ROLE_AGENT"
        self.assertEqual(self.post(invalid).json()["error"]["code"], -32602)

    def test_requires_a2a_version_header_and_supports_query_parameter(self):
        missing = self.client.post("/a2a", json=_request("1 + 1"))
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(missing.json()["error"]["code"], -32009)
        self.assertEqual(missing.json()["error"]["data"]["requestedVersion"], "0.3")

        old = self.client.post("/a2a", json=_request("1 + 1"), headers={"A2A-Version": "0.3"})
        self.assertEqual(old.status_code, 400)
        self.assertEqual(old.json()["error"]["code"], -32009)

        query = self.client.post("/a2a?A2A-Version=1.0", json=_request("1 + 1"))
        self.assertEqual(query.status_code, 200)
        self.assertEqual(query.json()["result"]["message"]["role"], "ROLE_AGENT")

        patch_version = self.client.post(
            "/a2a", json=_request("1 + 1"), headers={"A2A-Version": "1.0.1"}
        )
        self.assertEqual(patch_version.status_code, 200)

    def test_rate_limit_is_bounded_and_uses_custom_error_code(self):
        for _ in range(a2a._RATE_LIMIT):
            response = self.post(_request("1 + 1"))
            self.assertEqual(response.status_code, 200)
        limited = self.post(_request("1 + 1"))
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.json()["error"]["code"], -32010)

    def test_chunked_body_is_capped_while_streaming(self):
        class ChunkedRequest:
            headers = {}
            query_params = {}
            client = None

            async def stream(self):
                yield b"{" + (b"x" * 9000)
                yield b"x" * 9000

        response = asyncio.run(a2a.a2a_rpc(ChunkedRequest()))
        self.assertEqual(response.status_code, 413)
        self.assertEqual(json.loads(response.body)["error"]["code"], -32600)

    def test_rejects_malformed_and_oversized_bodies(self):
        malformed = self.client.post(
            "/a2a", content="{",
            headers={"content-type": "application/json", "A2A-Version": "1.0"},
        )
        self.assertEqual(malformed.json()["error"]["code"], -32700)

        oversized = self.client.post(
            "/a2a",
            content="x" * (a2a._MAX_BODY_BYTES + 1),
            headers={"content-type": "application/json", "A2A-Version": "1.0"},
        )
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(oversized.json()["error"]["code"], -32600)


if __name__ == "__main__":
    unittest.main()

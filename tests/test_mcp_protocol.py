import asyncio
import hashlib
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient

import main
from app.api import mcp


PROTOCOL = mcp.PROTOCOL_VERSION
BASE_HEADERS = {
    "content-type": "application/json",
    "accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": PROTOCOL,
    "Mcp-Method": "tools/list",
}


def _request(method="tools/list", params=None, request_id="mcp-1"):
    values = params if params is not None else {}
    values.setdefault("_meta", {
        "io.modelcontextprotocol/protocolVersion": PROTOCOL,
        "io.modelcontextprotocol/clientInfo": {"name": "AKSI-test-client", "version": "1.0"},
        "io.modelcontextprotocol/clientCapabilities": {},
    })
    return {"jsonrpc": "2.0", "id": request_id, "method": method, "params": values}


def _post(client, method="tools/list", params=None, headers=None, request_id="mcp-1"):
    request = _request(method, params, request_id)
    merged = dict(BASE_HEADERS)
    merged["Mcp-Method"] = method
    if method == "tools/call" and isinstance(params, dict) and isinstance(params.get("name"), str):
        merged["Mcp-Name"] = params["name"]
    if headers:
        merged.update(headers)
    return client.post("/mcp", json=request, headers=merged)


class MCPProtocolTests(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(main.app)
        mcp._RATE_BUCKETS.clear()
        mcp._ASK_BUCKETS.clear()

    def test_status_is_registered(self):
        response = self.client.get("/api/mcp/status")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["protocol_version"], PROTOCOL)
        self.assertFalse(body["external_write_actions"])
        self.assertFalse(body["paid_models"])

    def test_server_discovery_is_available_and_advertises_capabilities(self):
        response = _post(self.client, "server/discover")
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]
        self.assertEqual(result["supportedVersions"], [PROTOCOL])
        self.assertEqual(result["serverInfo"]["name"], "AKSI")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(result["cacheScope"], "public")
        self.assertEqual(result["resultType"], "complete")

    def test_tools_list_declares_only_read_only_tools(self):
        response = _post(self.client)
        self.assertEqual(response.status_code, 200)
        body = response.json()["result"]
        names = {tool["name"] for tool in body["tools"]}
        self.assertEqual(names, {
            "aksi.agent_info", "aksi.list_specialists", "aksi.calculate", "aksi.verify_digest", "aksi.ask"
        })
        self.assertTrue(all(tool["annotations"]["readOnlyHint"] for tool in body["tools"]))
        self.assertEqual(body["cacheScope"], "public")
        self.assertEqual(body["resultType"], "complete")

    def test_agent_info_and_specialist_list(self):
        info = _post(self.client, "tools/call", {"name": "aksi.agent_info", "arguments": {}})
        self.assertEqual(info.status_code, 200)
        self.assertEqual(info.json()["result"]["structuredContent"]["name"], "AKSI")
        self.assertFalse(info.json()["result"]["structuredContent"]["external_write_actions"])

        specialists = _post(self.client, "tools/call", {"name": "aksi.list_specialists", "arguments": {}})
        self.assertEqual(specialists.status_code, 200)
        self.assertGreaterEqual(len(specialists.json()["result"]["structuredContent"]["specialists"]), 1)

    def test_calculate_uses_bounded_math(self):
        response = _post(self.client, "tools/call", {
            "name": "aksi.calculate", "arguments": {"expression": "(125 * 8) / 5"}
        })
        self.assertEqual(response.status_code, 200)
        result = response.json()["result"]["structuredContent"]
        self.assertEqual(result["result"], 200.0)
        self.assertFalse(result["side_effects"])

    def test_calculator_rejects_code_and_extra_arguments(self):
        invalid = _post(self.client, "tools/call", {
            "name": "aksi.calculate", "arguments": {"expression": "__import__('os')", "extra": True}
        })
        self.assertTrue(invalid.json()["result"]["isError"])

        unknown = _post(self.client, "tools/call", {
            "name": "aksi.calculate", "arguments": {"expression": "2 ** 100000"}
        })
        self.assertTrue(unknown.json()["result"]["isError"])

    def test_verify_digest_checks_integrity_without_claiming_truth(self):
        payload = "AKSI verified content"
        digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
        valid = _post(self.client, "tools/call", {
            "name": "aksi.verify_digest", "arguments": {"payload": payload, "sha256": digest}
        })
        result = valid.json()["result"]["structuredContent"]
        self.assertTrue(result["matches"])
        self.assertFalse(result["side_effects"])
        self.assertIn("not authorship", result["verification_scope"])

        invalid = _post(self.client, "tools/call", {
            "name": "aksi.verify_digest", "arguments": {"payload": payload, "sha256": "0" * 64}
        })
        self.assertFalse(invalid.json()["result"]["structuredContent"]["matches"])

    def test_ask_returns_structured_no_paid_model_result(self):
        fake = {
            "ok": True, "summary": "Evidence-aware sample answer.",
            "agents_run": ["guardian", "analyst"], "digest": "abc123",
            "digest_alg": "SHA-256 (non-authenticating)",
        }
        with patch.object(mcp, "run_swarm", new=AsyncMock(return_value=fake)):
            response = _post(self.client, "tools/call", {
                "name": "aksi.ask", "arguments": {"question": "Explain a safe design."}
            })
        self.assertEqual(response.status_code, 200)
        data = response.json()["result"]["structuredContent"]
        self.assertEqual(data["answer"], "Evidence-aware sample answer.")
        self.assertFalse(data["paid_models"])
        self.assertFalse(data["external_write_actions"])
        self.assertIn("not a formal proof", data["epistemic_status"])

    def test_ask_timeout_fails_without_action(self):
        async def slow(_question):
            await asyncio.sleep(0.05)
            return {"ok": True, "summary": "late"}
        with patch.object(mcp, "run_swarm", new=slow), patch.object(mcp.asyncio, "wait_for", side_effect=asyncio.TimeoutError):
            response = _post(self.client, "tools/call", {
                "name": "aksi.ask", "arguments": {"question": "Explain a safe design."}
            })
        self.assertTrue(response.json()["result"]["isError"])
        self.assertIn("timed out", response.json()["result"]["content"][0]["text"])

    def test_protocol_and_header_mismatches_are_rejected(self):
        wrong_version = _post(self.client, headers={"MCP-Protocol-Version": "2025-11-25"})
        self.assertEqual(wrong_version.status_code, 400)
        self.assertEqual(wrong_version.json()["error"]["code"], -32022)

        wrong_method = _post(self.client, headers={"Mcp-Method": "tools/call"})
        self.assertEqual(wrong_method.status_code, 400)
        self.assertEqual(wrong_method.json()["error"]["code"], -32020)

        wrong_name = _post(self.client, "tools/call", {
            "name": "aksi.agent_info", "arguments": {}
        }, headers={"Mcp-Name": "aksi.calculate"})
        self.assertEqual(wrong_name.status_code, 400)
        self.assertEqual(wrong_name.json()["error"]["code"], -32020)

    def test_requires_protocol_metadata_and_accept_headers(self):
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
        headers = dict(BASE_HEADERS)
        headers["Mcp-Method"] = "tools/list"
        response = self.client.post("/mcp", json=request, headers=headers)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()["error"]["code"], -32602)

        missing_accept = _post(self.client, headers={"accept": "application/json"})
        self.assertEqual(missing_accept.status_code, 406)

    def test_origin_is_validated_for_post_and_preflight(self):
        denied = _post(self.client, headers={"Origin": "https://attacker.example"})
        self.assertEqual(denied.status_code, 403)
        allowed = _post(self.client, headers={"Origin": "https://milana808.github.io"})
        self.assertEqual(allowed.status_code, 200)

        denied_preflight = self.client.options(
            "/mcp",
            headers={
                "Origin": "https://attacker.example",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,mcp-protocol-version,mcp-method",
            },
        )
        self.assertEqual(denied_preflight.status_code, 403)

        allowed_preflight = self.client.options(
            "/mcp",
            headers={
                "Origin": "https://milana808.github.io",
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,mcp-protocol-version,mcp-method",
            },
        )
        self.assertEqual(allowed_preflight.status_code, 200)

    def test_unknown_method_returns_404(self):
        response = _post(self.client, "resources/list")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["error"]["code"], -32601)

    def test_rate_limit_is_bounded(self):
        for _ in range(mcp.RATE_LIMIT):
            self.assertEqual(_post(self.client).status_code, 200)
        limited = _post(self.client)
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.json()["error"]["code"], -32004)

    def test_chunked_body_is_limited_during_streaming(self):
        class FakeRequest:
            headers = BASE_HEADERS
            client = SimpleNamespace(host="unit-test")
            async def stream(self):
                yield b"{" + b"x" * 9000
                yield b"x" * 9000

        response = asyncio.run(mcp.mcp_endpoint(FakeRequest()))
        self.assertEqual(response.status_code, 413)
        self.assertEqual(json.loads(response.body)["error"]["code"], -32600)


if __name__ == "__main__":
    unittest.main()

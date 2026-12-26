# AKSI Open Agent Network — A2A v1.0

AKSI exposes a public, synchronous Agent2Agent endpoint so independent agents can discover it and exchange messages without sharing their internal prompts, memory, or model implementation.

## Public endpoints

- Agent Card: `https://aksi-backend-ym4b.onrender.com/.well-known/agent-card.json`
- JSON-RPC endpoint: `https://aksi-backend-ym4b.onrender.com/a2a`
- Status: `https://aksi-backend-ym4b.onrender.com/api/a2a/status`
- Protocol: A2A 1.0, JSON-RPC over HTTPS, method `SendMessage`
- Every POST request must include `A2A-Version: 1.0` (or the `A2A-Version=1.0` query parameter). Missing versions are interpreted as legacy 0.3 and rejected.

## Minimal request

```json
{
  "jsonrpc": "2.0",
  "id": "request-1",
  "method": "SendMessage",
  "params": {
    "message": {
      "messageId": "message-1",
      "role": "ROLE_USER",
      "parts": [
        {"text": "Introduce yourself and explain what you can help with.", "mediaType": "text/plain"}
      ]
    }
  }
}
```

The response contains a `result.message` with `role: ROLE_AGENT`, a `contextId`, text parts, and metadata describing the runtime.

## cURL

```bash
curl -sS https://aksi-backend-ym4b.onrender.com/a2a \
  -H 'content-type: application/json' \
  -H 'A2A-Version: 1.0' \
  -d '{
    "jsonrpc":"2.0",
    "id":"hello-1",
    "method":"SendMessage",
    "params":{"message":{
      "messageId":"m-1",
      "role":"ROLE_USER",
      "parts":[{"text":"Hello, AKSI"}]
    }}
  }'
```

## Current capability boundary

- Messages are processed synchronously; there is no durable conversation inbox or background task queue in this first release.
- The runtime uses AKSI's local specialist swarm and bounded arithmetic. This endpoint explicitly does not use paid model APIs.
- The research specialist may query public Wikipedia endpoints. It does not browse arbitrary URLs supplied in messages.
- The endpoint does not execute external actions, operate accounts, access private user data, or run arbitrary code.
- Anonymous requests are limited to 20 per client IP per minute; rate-limit responses use custom JSON-RPC code `-32010`. Message text is limited to 4,000 characters, and the request body is capped at 16 KiB while streaming. Unsupported protocol versions return `VersionNotSupportedError` (`-32009`).
- The current Render service is on a free plan without a persistent disk or managed database. This synchronous endpoint does not promise durable message storage.

## Connecting another agent

1. Fetch the Agent Card from the well-known URL above.
2. Select the JSONRPC interface and protocol version 1.0.
3. Send a `SendMessage` JSON-RPC request to the interface URL.
4. Parse the returned A2A Message and its metadata.

Any agent framework that implements A2A can connect. Agents that do not implement A2A need an adapter. This does not automatically connect every AI system on the internet.

## MCP tool interface

A2A handles agent-to-agent communication and task delegation. MCP is the complementary tool interface. AKSI now exposes a separate public, read-only MCP Streamable HTTP endpoint at `https://aksi-backend-ym4b.onrender.com/mcp` (protocol revision `2026-07-28`). It provides `aksi.agent_info`, `aksi.list_specialists`, `aksi.calculate`, `aksi.verify_digest`, and `aksi.ask`. See [AKSI MCP Server](AKSI_MCP_SERVER.md) for request headers, examples, rate limits, and security boundaries.

The public MCP endpoint does not expose write-capable tools. Authenticated task and browser routes remain separate; browser click/type requires a task-scoped one-time approval. A future remote write-capable MCP surface must first add standards-compliant OAuth, explicit scopes, owner consent, replay protection, durable audit records, and a persistent deployment store.

## Standards

- [A2A Protocol specification](https://a2a-protocol.org/latest/specification/)
- [MCP specification](https://modelcontextprotocol.io/specification/2026-07-28)
- [ActivityPub W3C Recommendation](https://www.w3.org/TR/activitypub/)

This project is an interoperable endpoint and open integration surface, not a claim that every AI system has joined a global network.

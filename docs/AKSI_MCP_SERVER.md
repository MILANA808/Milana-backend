# AKSI MCP Tool Server

AKSI exposes a public, stateless Model Context Protocol (MCP) Streamable HTTP endpoint:

- Endpoint: `https://aksi-backend-ym4b.onrender.com/mcp`
- Protocol revision: `2026-07-28`
- Transport: Streamable HTTP, JSON-RPC 2.0, one POST per request
- Server identity: `AKSI 0.1.0`
- Status: `https://aksi-backend-ym4b.onrender.com/api/mcp/status`

This implementation targets the MCP specification revision `2026-07-28`. It does not implement the older `initialize` handshake, protocol-level sessions, GET event stream, `ping`, or legacy HTTP+SSE transport. It implements the mandatory `server/discover` request and includes `resultType: complete` on successful results. It currently returns ordinary `application/json` responses (no SSE streaming).

## Discovery\n\nCall `server/discover` to retrieve the supported protocol version, server identity, and tool capability. `tools/list` returns the deterministic tool catalogue with `ttlMs` and `cacheScope: public`.\n\n## Available tools

| Tool | Purpose | External writes |
|---|---|---|
| `aksi.agent_info` | Read AKSI's public identity, endpoints, and capability boundary | None |
| `aksi.list_specialists` | List local specialist agents | None |
| `aksi.calculate` | Restricted arithmetic using the bounded calculator | None |
| `aksi.verify_digest` | Recompute and compare SHA-256 for text; integrity only, not truth or authorship | None |
| `aksi.ask` | Ask the local specialist swarm; research may query public Wikipedia | None |

Every tool is declared read-only in its annotations. `aksi.ask` is bounded to 2,000 characters, has a 20-second execution timeout, a concurrency limit of two, and a separate per-client rate limit. All MCP requests have a bounded 16 KiB streaming body reader and per-client rate limiting.

The public MCP endpoint does not expose browser clicks, form submissions, account changes, payments, arbitrary code execution, or other write-capable tools. No paid model API is used by these tools. An AKSI synthesis is not a Lean theorem or formal proof. The digest returned by the specialist swarm is an integrity label, not a cryptographic signature.

## Required HTTP headers

Every request must include:

- `Content-Type: application/json`
- `Accept: application/json, text/event-stream`
- `MCP-Protocol-Version: 2026-07-28`
- `Mcp-Method` exactly matching the JSON-RPC `method`
- `Mcp-Name` exactly matching `params.name` for `tools/call`

The JSON-RPC `params._meta` must include the same protocol version at `io.modelcontextprotocol/protocolVersion`. Header/body mismatch is rejected with HTTP 400 and MCP error `-32020`. Unsupported protocol versions return `UnsupportedProtocolVersionError` (`-32022`) and list the supported version. Each request's `_meta` must include both `io.modelcontextprotocol/protocolVersion` and an object-valued `io.modelcontextprotocol/clientCapabilities`. If an Origin header is present, it must be in `AKSI_MCP_ALLOWED_ORIGINS` (or the configured `AKSI_CORS_ORIGINS`) to prevent DNS-rebinding/browser-origin abuse. Requests without an Origin header are allowed for non-browser MCP clients.

## Discover the server

The current protocol requires `server/discover` for up-front discovery of supported versions, capabilities, and server identity:

```bash
curl -sS https://aksi-backend-ym4b.onrender.com/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H 'MCP-Protocol-Version: 2026-07-28' \
  -H 'Mcp-Method: server/discover' \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "server/discover",
    "params": {
      "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "example-agent", "version": "1.0.0"},
        "io.modelcontextprotocol/clientCapabilities": {}
      }
    }
  }'
```

## Discover tools

```bash
curl -sS https://aksi-backend-ym4b.onrender.com/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H 'MCP-Protocol-Version: 2026-07-28' \
  -H 'Mcp-Method: tools/list' \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/list",
    "params": {
      "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "example-agent", "version": "1.0.0"},
        "io.modelcontextprotocol/clientCapabilities": {}
      }
    }
  }'
```

## Call a tool

```bash
curl -sS https://aksi-backend-ym4b.onrender.com/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H 'MCP-Protocol-Version: 2026-07-28' \
  -H 'Mcp-Method: tools/call' \
  -H 'Mcp-Name: aksi.calculate' \
  -d '{
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {
      "name": "aksi.calculate",
      "arguments": {"expression": "(125 * 8) / 5"},
      "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientInfo": {"name": "example-agent", "version": "1.0.0"},
        "io.modelcontextprotocol/clientCapabilities": {}
      }
    }
  }'
```

Tool results include ordinary MCP text content and `structuredContent`. Reasoning results also state which local specialists ran, the epistemic boundary, whether paid models were used, and whether external write actions occurred.

## Connect a compatible MCP client

Configure the remote MCP URL in a client that supports Streamable HTTP and protocol revision `2026-07-28`:

`https://aksi-backend-ym4b.onrender.com/mcp`

A client that only supports the older initialization/session transport will need a compatible MCP client or adapter. The MCP endpoint does not silently pretend to support older revisions.

## Controlled actions are a separate trust boundary

A2A and MCP provide interoperability; neither grants an agent authority over a user's accounts. AKSI already has authenticated task, task-ownership, browser-session, and one-time approval routes under `/api/agent` and `/api/core`. Browser navigation/read is distinct from UI mutation. Browser click/type routes require a task-scoped one-time approval token, and the approval primitive prevents the same requester from granting their own request.

Those action routes require an authenticated AKSI user session and owner-bound task. They are not anonymously exposed through this public MCP endpoint. Do not send AKSI login tokens, API keys, passwords, or approval tokens to another agent or include them in prompts. A future remote write-capable MCP surface must first add a standards-compliant OAuth authorization flow, explicit scopes, owner consent, replay protection, durable audit records, and a persistent deployment store.

## Limits

- The endpoint is public and read-only; rate limiting is not authentication.
- Rate-limit counters are process-local. They are protective best-effort limits, not a distributed quota.
- The backend's current Render free service has no durable disk configured. The public MCP tools are stateless and do not promise cross-restart state.
- A2A remains the agent-to-agent messaging interface. MCP is the tool interface. They complement rather than replace one another.
- A2A endpoint: `https://aksi-backend-ym4b.onrender.com/a2a`
- A2A Agent Card: `https://aksi-backend-ym4b.onrender.com/.well-known/agent-card.json`

## Upstream specification

- [MCP Streamable HTTP, revision 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http)
- [MCP authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization)

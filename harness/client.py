"""
Async HTTP client for benchmarking MCP servers via Lambda/EC2 endpoints.
Measures t_connect, t_first_byte, t_total per request.
"""

from __future__ import annotations

import json
import time
from typing import Any

import httpx


def _mcp_path(tier: str) -> str:
    normalized = tier.strip("/")
    return f"/{normalized}/mcp" if normalized else "/mcp"


def _parse_sse_json_payload(body_text: str) -> dict[str, Any] | None:
    for line in body_text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("data:"):
            continue
        payload = stripped[len("data:") :].strip()
        if not payload:
            continue
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    return None


class McpHttpClient:
    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self.client = httpx.AsyncClient(
            base_url=self.base_url,
            http2=True,
            timeout=httpx.Timeout(connect=5.0, read=30.0, write=5.0, pool=10.0),
        )

    async def call_tool(
        self, tier: str, server_name: str, tool_name: str, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """POST /{tier}/{server_name}/{tool_name}. Returns timing + result dict."""
        path = f"/{tier}/{server_name}/{tool_name}"
        request_bytes = len(json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        t_start = time.perf_counter_ns()

        try:
            response = await self.client.post(path, json=payload)
            t_end = time.perf_counter_ns()
            server_duration = float(response.headers.get("X-Duration-Ms", "0"))
            response_bytes = len(response.content)

            return {
                "t_connect_ms": 0.0,
                "t_first_byte_ms": 0.0,
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": response.status_code,
                "payload_bytes": response_bytes,
                "request_bytes": request_bytes,
                "response_bytes": response_bytes,
                "body": response.content,
                "error": None if response.status_code == 200 else response.text[:500],
                "upstream_rate_limited": response.status_code == 429,
                "server_duration_ms": server_duration,
            }
        except httpx.TimeoutException as error:
            t_end = time.perf_counter_ns()
            return {
                "t_connect_ms": 0.0,
                "t_first_byte_ms": 0.0,
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": 504,
                "payload_bytes": 0,
                "request_bytes": request_bytes,
                "response_bytes": 0,
                "body": b"",
                "error": f"Timeout: {error}",
                "upstream_rate_limited": False,
                "server_duration_ms": 0.0,
            }

    async def mcp_request(
        self,
        tier: str,
        method: str,
        params: dict[str, Any] | None = None,
        rpc_id: str | int | None = 1,
        session_id: str | None = None,
    ) -> dict[str, Any]:
        """POST JSON-RPC request to /{tier}/mcp. Returns timing + parsed body."""
        path = _mcp_path(tier)
        headers: dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if rpc_id is not None:
            body["id"] = rpc_id
        if params is not None:
            body["params"] = params

        request_bytes = len(json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8"))
        t_start = time.perf_counter_ns()
        try:
            response = await self.client.post(path, json=body, headers=headers)
            t_end = time.perf_counter_ns()
            response_bytes = len(response.content)
            parsed_json: dict[str, Any] | None
            try:
                maybe_json = response.json()
                parsed_json = maybe_json if isinstance(maybe_json, dict) else None
            except ValueError:
                parsed_json = _parse_sse_json_payload(response.text)

            return {
                "t_connect_ms": 0.0,
                "t_first_byte_ms": 0.0,
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": response.status_code,
                "payload_bytes": response_bytes,
                "request_bytes": request_bytes,
                "response_bytes": response_bytes,
                "body": response.text,
                "json": parsed_json,
                "error": None if response.status_code == 200 else response.text[:500],
                "upstream_rate_limited": response.status_code == 429,
                "server_duration_ms": float(response.headers.get("X-Duration-Ms", "0")),
                "session_id": response.headers.get("Mcp-Session-Id"),
            }
        except httpx.TimeoutException as error:
            t_end = time.perf_counter_ns()
            return {
                "t_connect_ms": 0.0,
                "t_first_byte_ms": 0.0,
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": 504,
                "payload_bytes": 0,
                "request_bytes": request_bytes,
                "response_bytes": 0,
                "body": "",
                "json": None,
                "error": f"Timeout: {error}",
                "upstream_rate_limited": False,
                "server_duration_ms": 0.0,
                "session_id": session_id,
            }

    async def mcp_initialize_session(self, tier: str) -> dict[str, Any]:
        """Initialize an MCP session for a tier and send initialized notification."""
        init_result = await self.mcp_request(
            tier,
            "initialize",
            params={
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "mcp-benchmark-harness", "version": "1.0"},
            },
            rpc_id=1,
        )
        session_id = init_result.get("session_id")
        notify_result = await self.mcp_request(
            tier,
            "notifications/initialized",
            params=None,
            rpc_id=None,
            session_id=session_id if isinstance(session_id, str) else None,
        )
        return {
            "initialize": init_result,
            "initialized_notification": notify_result,
            "session_id": (
                session_id
                if isinstance(session_id, str) and session_id
                else notify_result.get("session_id")
            ),
        }

    async def mcp_list_tools(self, tier: str, session_id: str | None = None) -> dict[str, Any]:
        """List tools for a tier over JSON-RPC."""
        return await self.mcp_request(tier, "tools/list", params={}, rpc_id=2, session_id=session_id)

    async def mcp_call_tool(
        self,
        tier: str,
        tool_name: str,
        arguments: dict[str, Any],
        session_id: str | None = None,
        rpc_id: str | int = 3,
    ) -> dict[str, Any]:
        """Call a single MCP tool over JSON-RPC."""
        return await self.mcp_request(
            tier,
            "tools/call",
            params={"name": tool_name, "arguments": arguments},
            rpc_id=rpc_id,
            session_id=session_id,
        )

    async def mcp_head(self, tier: str) -> dict[str, Any]:
        """HEAD /{tier}/mcp. Useful for connector discovery checks."""
        path = _mcp_path(tier)
        t_start = time.perf_counter_ns()
        try:
            response = await self.client.head(
                path,
                headers={"Accept": "application/json, text/event-stream"},
            )
            t_end = time.perf_counter_ns()
            return {
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": response.status_code,
                "headers": dict(response.headers),
                "error": None if response.status_code == 200 else response.text[:500],
                "session_id": response.headers.get("Mcp-Session-Id"),
            }
        except httpx.TimeoutException as error:
            t_end = time.perf_counter_ns()
            return {
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": 504,
                "headers": {},
                "error": f"Timeout: {error}",
                "session_id": None,
            }

    async def health_check(self, tier: str) -> bool:
        """GET /{tier}/health. Returns True if healthy."""
        try:
            response = await self.client.get(f"/{tier}/health")
            return response.status_code == 200
        except Exception:
            return False

    async def close(self) -> None:
        await self.client.aclose()

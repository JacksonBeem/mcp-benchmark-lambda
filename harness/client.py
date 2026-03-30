"""
Async HTTP client for benchmarking MCP servers via Lambda/EC2 endpoints.
Measures t_connect, t_first_byte, t_total per request.
"""

from __future__ import annotations

import time
from typing import Any

import httpx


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
        t_start = time.perf_counter_ns()

        try:
            response = await self.client.post(path, json=payload)
            t_end = time.perf_counter_ns()
            server_duration = float(response.headers.get("X-Duration-Ms", "0"))

            return {
                "t_connect_ms": 0.0,
                "t_first_byte_ms": 0.0,
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": response.status_code,
                "payload_bytes": len(response.content),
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
        path = f"/{tier}/mcp"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        if session_id:
            headers["Mcp-Session-Id"] = session_id

        body: dict[str, Any] = {"jsonrpc": "2.0", "method": method}
        if rpc_id is not None:
            body["id"] = rpc_id
        if params is not None:
            body["params"] = params

        t_start = time.perf_counter_ns()
        try:
            response = await self.client.post(path, json=body, headers=headers)
            t_end = time.perf_counter_ns()
            parsed_json: dict[str, Any] | None
            try:
                maybe_json = response.json()
                parsed_json = maybe_json if isinstance(maybe_json, dict) else None
            except ValueError:
                parsed_json = None

            return {
                "t_connect_ms": 0.0,
                "t_first_byte_ms": 0.0,
                "t_total_ms": (t_end - t_start) / 1e6,
                "status": response.status_code,
                "payload_bytes": len(response.content),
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
                "body": "",
                "json": None,
                "error": f"Timeout: {error}",
                "upstream_rate_limited": False,
                "server_duration_ms": 0.0,
                "session_id": session_id,
            }

    async def mcp_head(self, tier: str) -> dict[str, Any]:
        """HEAD /{tier}/mcp. Useful for connector discovery checks."""
        path = f"/{tier}/mcp"
        t_start = time.perf_counter_ns()
        try:
            response = await self.client.head(path)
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

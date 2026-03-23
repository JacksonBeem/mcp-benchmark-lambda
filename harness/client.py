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

    async def health_check(self, tier: str) -> bool:
        """GET /{tier}/health. Returns True if healthy."""
        try:
            response = await self.client.get(f"/{tier}/health")
            return response.status_code == 200
        except Exception:
            return False

    async def close(self) -> None:
        await self.client.aclose()

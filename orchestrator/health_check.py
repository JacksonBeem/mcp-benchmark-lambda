"""
Health check: verifies all MCP server endpoints are responding.
Gates benchmark execution - all must pass before proceeding.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import click
import httpx

TIERS = ["light", "medium", "heavy"]


async def check_endpoint(base_url: str, tier: str, max_retries: int = 10) -> dict[str, Any]:
    """Check /{tier}/health. Returns tool list or raises."""
    async with httpx.AsyncClient(timeout=15.0) as client:
        for attempt in range(max_retries):
            try:
                response = await client.get(f"{base_url}/{tier}/health")
                if response.status_code == 200:
                    data = response.json()
                    return {"tier": tier, "status": "ok", "servers": data.get("servers", {})}
            except (httpx.ConnectError, httpx.TimeoutException):
                pass

            wait_seconds = min(2**attempt, 30)
            await asyncio.sleep(wait_seconds)

    raise RuntimeError(
        f"Health check failed for {base_url}/{tier}/health after {max_retries} retries"
    )


async def check_all(endpoints: dict[str, str]) -> dict[str, dict[str, dict[str, Any]]]:
    """Check all platform endpoints. endpoints = {"lambda": "...", "ec2": "..."}."""
    results: dict[str, dict[str, dict[str, Any]]] = {}
    for platform, base_url in endpoints.items():
        results[platform] = {}
        for tier in TIERS:
            results[platform][tier] = await check_endpoint(base_url, tier)
    return results


@click.command()
@click.option("--lambda-endpoint", type=str, required=False, help="Lambda API Gateway URL")
@click.option("--ec2-endpoint", type=str, required=False, help="EC2 HTTP endpoint URL")
def main(lambda_endpoint: str | None, ec2_endpoint: str | None) -> None:
    """Run health checks on all deployed endpoints."""
    endpoints: dict[str, str] = {}
    if lambda_endpoint:
        endpoints["lambda"] = lambda_endpoint.rstrip("/")
    if ec2_endpoint:
        endpoints["ec2"] = ec2_endpoint.rstrip("/")

    if not endpoints:
        click.echo("ERROR: Provide at least one endpoint.")
        raise SystemExit(1)

    results = asyncio.run(check_all(endpoints))
    for platform, tiers in results.items():
        for tier, data in tiers.items():
            servers = data.get("servers", {})
            tool_count = sum(len(tools) for tools in servers.values())
            click.echo(f"  OK  {platform}/{tier}: {len(servers)} servers, {tool_count} tools")

    Path("results/health_check.json").write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

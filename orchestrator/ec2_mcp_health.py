"""
Health check helper for the EC2 MCP transport.
Verifies shared and/or tiered MCP endpoints using initialize -> initialized -> tools/list.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
import sys
from typing import Any

import click

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from harness.client import McpHttpClient


ROUTES_BY_LAYOUT: dict[str, list[str]] = {
    "shared": [""],
    "tiered": ["light", "medium", "heavy"],
    "both": ["", "light", "medium", "heavy"],
}


def _route_label(route_prefix: str) -> str:
    return route_prefix or "shared"


async def _check_route(
    client: McpHttpClient,
    route_prefix: str,
    max_retries: int = 6,
) -> dict[str, Any]:
    last_error: str | None = None
    for attempt in range(max_retries):
        try:
            head_result = await client.mcp_head(route_prefix)
            session = await client.mcp_initialize_session(route_prefix)
            list_result = await client.mcp_list_tools(
                route_prefix,
                session_id=session.get("session_id") if isinstance(session.get("session_id"), str) else None,
            )
            tool_names: list[str] = []
            body = list_result.get("json")
            if isinstance(body, dict):
                result = body.get("result")
                if isinstance(result, dict):
                    raw_tools = result.get("tools")
                    if isinstance(raw_tools, list):
                        for tool in raw_tools:
                            if isinstance(tool, dict) and isinstance(tool.get("name"), str):
                                tool_names.append(str(tool["name"]))

            if int(head_result.get("status", 0) or 0) == 200 and int(list_result.get("status", 0) or 0) == 200:
                return {
                    "route": _route_label(route_prefix),
                    "status": "ok",
                    "head_status": int(head_result.get("status", 0) or 0),
                    "initialize_status": int(session["initialize"].get("status", 0) or 0),
                    "initialized_notification_status": int(
                        session["initialized_notification"].get("status", 0) or 0
                    ),
                    "list_status": int(list_result.get("status", 0) or 0),
                    "tool_count": len(tool_names),
                    "tool_names": tool_names,
                }
        except Exception as error:  # pragma: no cover - defensive transport probe
            last_error = str(error)

        await asyncio.sleep(min(2**attempt, 10))

    return {
        "route": _route_label(route_prefix),
        "status": "error",
        "error": last_error or "Unknown MCP health-check failure",
    }


async def run_ec2_mcp_health(endpoint: str, layout: str) -> dict[str, Any]:
    client = McpHttpClient(endpoint)
    try:
        route_results = []
        for route_prefix in ROUTES_BY_LAYOUT[layout]:
            route_results.append(await _check_route(client, route_prefix))
        return {
            "endpoint": endpoint,
            "layout": layout,
            "routes": route_results,
        }
    finally:
        await client.close()


@click.command()
@click.option("--endpoint", required=True, type=str, help="EC2 MCP base URL, e.g. http://1.2.3.4:3000")
@click.option(
    "--layout",
    type=click.Choice(["shared", "tiered", "both"]),
    default="both",
    show_default=True,
    help="Which EC2 MCP route layout to verify.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path, dir_okay=False),
    default=Path("results/ec2_mcp_health.json"),
    show_default=True,
)
def main(endpoint: str, layout: str, output: Path) -> None:
    """Run MCP-level health checks against the EC2 shared/tiered transport."""
    result = asyncio.run(run_ec2_mcp_health(endpoint.rstrip("/"), layout))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2), encoding="utf-8")

    for route in result["routes"]:
        if route["status"] == "ok":
            click.echo(
                f"  OK  {_route_label(route['route'] if route['route'] != 'shared' else '')}: "
                f"tools={route['tool_count']} head={route['head_status']} list={route['list_status']}"
            )
        else:
            click.echo(f"  FAIL {_route_label(route['route'] if route['route'] != 'shared' else '')}: {route['error']}")

    if any(route["status"] != "ok" for route in result["routes"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()

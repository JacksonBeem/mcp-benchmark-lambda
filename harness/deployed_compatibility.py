from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any

from pydantic import BaseModel, Field

from harness.client import McpHttpClient
from harness.compatibility_audit import RegistryDocument, ServerRegistryEntry, _load_registry_document


class DeployedToolDefinition(BaseModel):
    name: str
    legacy_name: str | None = None
    description: str | None = None


class TierTransportStatus(BaseModel):
    tier: str
    head_status: int | None = None
    initialize_status: int | None = None
    initialized_notification_status: int | None = None
    list_status: int | None = None
    session_id: str | None = None
    tool_count: int = 0
    error: str | None = None


class DeployedCompatibilityResult(BaseModel):
    id: int
    slug: str
    display_name: str
    tier: str | None = None
    listed: bool = False
    listed_tools: list[str] = Field(default_factory=list)
    probe_tool: str | None = None
    probe_payload: dict[str, object] = Field(default_factory=dict)
    probe_http_status: int | None = None
    probe_duration_ms: float | None = None
    rpc_error_code: int | None = None
    rpc_error_message: str | None = None
    status: str
    error: str | None = None
    notes: str | None = None


class DeployedCompatibilityReport(BaseModel):
    generated_at: str
    registry_path: str
    template_path: str
    endpoint_url: str
    total_servers: int
    status_counts: dict[str, int]
    tier_transport: list[TierTransportStatus]
    results: list[DeployedCompatibilityResult]


def parse_template_assignments(template_path: Path) -> dict[str, str]:
    content = template_path.read_text(encoding="utf-8")
    assignments: dict[str, str] = {}
    function_name: str | None = None
    function_to_tier = {
        "LightFunction": "light",
        "MediumFunction": "medium",
        "HeavyFunction": "heavy",
    }
    function_pattern = re.compile(r"^  ([A-Za-z0-9]+Function):\s*$")
    mcp_pattern = re.compile(r'^\s*MCP_SERVERS:\s*"([^"]*)"\s*$')

    for raw_line in content.splitlines():
        function_match = function_pattern.match(raw_line)
        if function_match:
            function_name = function_match.group(1)
            continue

        mcp_match = mcp_pattern.match(raw_line)
        if not mcp_match or function_name not in function_to_tier:
            continue

        tier = function_to_tier[function_name]
        for spec in mcp_match.group(1).split(","):
            part = spec.strip()
            if not part:
                continue
            server_name = part.split(":", 1)[0].strip()
            if server_name:
                assignments[server_name] = tier
        function_name = None

    return assignments


def _extract_tools(raw_result: dict[str, Any]) -> list[DeployedToolDefinition]:
    body = raw_result.get("json")
    if not isinstance(body, dict):
        return []

    result = body.get("result")
    if not isinstance(result, dict):
        return []

    raw_tools = result.get("tools")
    if not isinstance(raw_tools, list):
        return []

    tools: list[DeployedToolDefinition] = []
    for item in raw_tools:
        if not isinstance(item, dict):
            continue
        annotations = item.get("annotations")
        legacy_name: str | None = None
        if isinstance(annotations, dict):
            legacy = annotations.get("legacy_name")
            if isinstance(legacy, str):
                legacy_name = legacy
        name = item.get("name")
        if isinstance(name, str):
            description = item.get("description")
            tools.append(
                DeployedToolDefinition(
                    name=name,
                    legacy_name=legacy_name,
                    description=description if isinstance(description, str) else None,
                )
            )
    return tools


def _tier_probe_tool(
    entry: ServerRegistryEntry,
    tier_tools: list[DeployedToolDefinition],
) -> tuple[DeployedToolDefinition | None, dict[str, object]]:
    matching_tools = [
        tool
        for tool in tier_tools
        if tool.name.startswith(f"{entry.slug}__")
        or tool.legacy_name == f"{entry.slug}/{entry.probe.tool_name}"
        or (
            tool.legacy_name is not None
            and any(tool.legacy_name == f"{entry.slug}/{expected}" for expected in entry.expected_tools)
        )
    ]

    if entry.probe.tool_name:
        for tool in matching_tools:
            if tool.legacy_name == f"{entry.slug}/{entry.probe.tool_name}":
                return tool, dict(entry.probe.arguments)
            suffix = tool.name.split("__", 1)[1] if "__" in tool.name else tool.name
            if suffix == entry.probe.tool_name:
                return tool, dict(entry.probe.arguments)

    for expected in entry.expected_tools:
        for tool in matching_tools:
            if tool.legacy_name == f"{entry.slug}/{expected}":
                return tool, {}
            suffix = tool.name.split("__", 1)[1] if "__" in tool.name else tool.name
            if suffix == expected:
                return tool, {}

    if matching_tools:
        return matching_tools[0], {}

    return None, {}


async def run_deployed_compatibility_audit(
    endpoint_url: str,
    registry_path: Path,
    template_path: Path,
    output_path: Path,
) -> DeployedCompatibilityReport:
    registry: RegistryDocument = _load_registry_document(registry_path)
    template_assignments = parse_template_assignments(template_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    client = McpHttpClient(endpoint_url)
    try:
        tier_tools: dict[str, list[DeployedToolDefinition]] = {}
        tier_status_map: dict[str, TierTransportStatus] = {}

        for tier in ("light", "medium", "heavy"):
            status = TierTransportStatus(tier=tier)

            head_result = await client.mcp_head(tier)
            status.head_status = int(head_result["status"])
            if head_result.get("error"):
                status.error = str(head_result["error"])

            init_result = await client.mcp_request(tier, "initialize", params={}, rpc_id=1)
            status.initialize_status = int(init_result["status"])
            session_id = init_result.get("session_id")
            if isinstance(session_id, str) and session_id:
                status.session_id = session_id

            notify_result = await client.mcp_request(
                tier,
                "notifications/initialized",
                params={},
                rpc_id=None,
                session_id=status.session_id,
            )
            status.initialized_notification_status = int(notify_result["status"])
            if not status.session_id:
                notify_session = notify_result.get("session_id")
                if isinstance(notify_session, str) and notify_session:
                    status.session_id = notify_session

            list_result = await client.mcp_request(
                tier,
                "tools/list",
                params={},
                rpc_id=2,
                session_id=status.session_id,
            )
            status.list_status = int(list_result["status"])
            tools = _extract_tools(list_result)
            status.tool_count = len(tools)

            if status.list_status != 200:
                json_body = list_result.get("json")
                if isinstance(json_body, dict):
                    rpc_error = json_body.get("error")
                    if isinstance(rpc_error, dict):
                        message = rpc_error.get("message")
                        if isinstance(message, str):
                            status.error = message
                elif list_result.get("error"):
                    status.error = str(list_result["error"])

            tier_tools[tier] = tools
            tier_status_map[tier] = status

        results: list[DeployedCompatibilityResult] = []
        for entry in registry.servers:
            tier = template_assignments.get(entry.slug)
            if tier is None:
                results.append(
                    DeployedCompatibilityResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        status="not_deployed",
                        error="Server not assigned in sam/poc/template.yaml",
                        notes=entry.notes,
                    )
                )
                continue

            transport_status = tier_status_map[tier]
            tools = tier_tools[tier]
            server_tools = [
                tool
                for tool in tools
                if tool.name.startswith(f"{entry.slug}__")
                or (tool.legacy_name is not None and tool.legacy_name.startswith(f"{entry.slug}/"))
            ]

            if transport_status.list_status != 200:
                results.append(
                    DeployedCompatibilityResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        tier=tier,
                        listed=False,
                        status="tier_list_failed",
                        error=transport_status.error or "tools/list failed for tier",
                        notes=entry.notes,
                    )
                )
                continue

            listed_names = [tool.name for tool in server_tools]
            probe_tool, payload = _tier_probe_tool(entry, tools)
            if probe_tool is None:
                results.append(
                    DeployedCompatibilityResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        tier=tier,
                        listed=bool(server_tools),
                        listed_tools=listed_names,
                        status="listed_no_probe_tool" if server_tools else "not_listed",
                        error=(
                            "Server exposed tools, but no probe tool could be matched"
                            if server_tools
                            else "No tools for this server were listed in deployed tier"
                        ),
                        notes=entry.notes,
                    )
                )
                continue

            call_result = await client.mcp_request(
                tier,
                "tools/call",
                params={"name": probe_tool.name, "arguments": payload},
                rpc_id=3,
                session_id=transport_status.session_id,
            )

            rpc_error_code: int | None = None
            rpc_error_message: str | None = None
            status = "probe_pass"
            error: str | None = None
            body = call_result.get("json")
            if int(call_result["status"]) != 200:
                status = "probe_http_fail"
                error = str(call_result.get("error") or "Non-200 HTTP response")
            elif isinstance(body, dict):
                raw_error = body.get("error")
                if isinstance(raw_error, dict):
                    status = "probe_rpc_fail"
                    error_message = raw_error.get("message")
                    rpc_error_message = error_message if isinstance(error_message, str) else None
                    error_code = raw_error.get("code")
                    rpc_error_code = error_code if isinstance(error_code, int) else None
                    error = rpc_error_message or "RPC error"

            results.append(
                DeployedCompatibilityResult(
                    id=entry.id,
                    slug=entry.slug,
                    display_name=entry.display_name,
                    tier=tier,
                    listed=bool(server_tools),
                    listed_tools=listed_names,
                    probe_tool=probe_tool.name,
                    probe_payload=payload,
                    probe_http_status=int(call_result["status"]),
                    probe_duration_ms=float(call_result["t_total_ms"]),
                    rpc_error_code=rpc_error_code,
                    rpc_error_message=rpc_error_message,
                    status=status,
                    error=error,
                    notes=entry.notes,
                )
            )

        counts = Counter(item.status for item in results)
        report = DeployedCompatibilityReport(
            generated_at=datetime.now(timezone.utc).isoformat(),
            registry_path=str(registry_path),
            template_path=str(template_path),
            endpoint_url=endpoint_url,
            total_servers=len(results),
            status_counts=dict(sorted(counts.items(), key=lambda kv: kv[0])),
            tier_transport=[tier_status_map[tier] for tier in ("light", "medium", "heavy")],
            results=results,
        )
        output_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        return report
    finally:
        await client.close()


def run_deployed_compatibility_audit_sync(
    endpoint_url: str,
    registry_path: Path,
    template_path: Path,
    output_path: Path,
) -> DeployedCompatibilityReport:
    return asyncio.run(
        run_deployed_compatibility_audit(
            endpoint_url=endpoint_url,
            registry_path=registry_path,
            template_path=template_path,
            output_path=output_path,
        )
    )

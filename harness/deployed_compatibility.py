from __future__ import annotations

import asyncio
import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from harness.client import McpHttpClient
from harness.compatibility_audit import (
    RegistryDocument,
    ServerRegistryEntry,
    _load_registry_document,
    select_probe_variant,
)
from harness.deployment_config import load_deployment_config


class DeployedToolDefinition(BaseModel):
    name: str
    legacy_name: str | None = None
    description: str | None = None


class TierTransportStatus(BaseModel):
    tier: str
    logical_id: str | None = None
    function_name: str | None = None
    route_prefix: str | None = None
    deployment_mode: str | None = None
    source_tier: str | None = None
    server_slug: str | None = None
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
    probe_variant_id: str | None = None
    probe_tool: str | None = None
    probe_payload: dict[str, object] = Field(default_factory=dict)
    probe_http_status: int | None = None
    probe_duration_ms: float | None = None
    probe_reported_duration_ms: float | None = None
    rpc_error_code: int | None = None
    rpc_error_message: str | None = None
    status: str
    error: str | None = None
    notes: str | None = None


class DeployedCompatibilityReport(BaseModel):
    generated_at: str
    deployment_mode: str | None = None
    run_index: int = 0
    registry_path: str
    template_path: str
    endpoint_url: str
    total_servers: int
    status_counts: dict[str, int]
    tier_transport: list[TierTransportStatus]
    results: list[DeployedCompatibilityResult]


def _tool_matches_entry(entry: ServerRegistryEntry, tool: DeployedToolDefinition, tool_name: str | None = None) -> bool:
    requested_name = tool_name or entry.probe.tool_name or entry.slug
    if tool.name == entry.slug:
        return True
    if tool.name == requested_name:
        return True
    if tool.name.startswith(f"{entry.slug}__"):
        return True
    if tool.legacy_name == f"{entry.slug}/{requested_name}":
        return True
    if tool.legacy_name is not None and any(
        tool.legacy_name == f"{entry.slug}/{expected}" for expected in entry.expected_tools
    ):
        return True
    return False


def parse_template_assignments(template_path: Path) -> dict[str, str]:
    return load_deployment_config(template_path).server_route_assignments()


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


def _extract_reported_duration_ms(body: dict[str, Any] | None) -> float | None:
    if not isinstance(body, dict):
        return None
    result = body.get("result")
    if not isinstance(result, dict):
        return None
    content = result.get("content")
    if not isinstance(content, list) or not content:
        return None
    first = content[0]
    if not isinstance(first, dict):
        return None
    text = first.get("text")
    if not isinstance(text, str):
        return None
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        return None
    if not isinstance(parsed, dict):
        return None
    duration_value = parsed.get("duration_ms")
    if isinstance(duration_value, (int, float)):
        return float(duration_value)
    return None


def _tier_probe_tool(
    entry: ServerRegistryEntry,
    tier_tools: list[DeployedToolDefinition],
    run_index: int = 0,
) -> tuple[DeployedToolDefinition | None, dict[str, object], str | None]:
    selected_probe, variant_id = select_probe_variant(entry, run_index=run_index)
    selected_tool_name = selected_probe.tool_name if selected_probe else entry.probe.tool_name
    matching_tools = [
        tool
        for tool in tier_tools
        if _tool_matches_entry(entry, tool, selected_tool_name)
    ]

    selected_arguments = dict(selected_probe.arguments) if selected_probe else dict(entry.probe.arguments)

    if selected_tool_name:
        for tool in matching_tools:
            if tool.name == selected_tool_name:
                return tool, selected_arguments, variant_id
            if tool.legacy_name == f"{entry.slug}/{selected_tool_name}":
                return tool, selected_arguments, variant_id
            suffix = tool.name.split("__", 1)[1] if "__" in tool.name else tool.name
            if suffix == selected_tool_name:
                return tool, selected_arguments, variant_id

    for expected in entry.expected_tools:
        for tool in matching_tools:
            if tool.legacy_name == f"{entry.slug}/{expected}":
                return tool, {}, variant_id
            suffix = tool.name.split("__", 1)[1] if "__" in tool.name else tool.name
            if suffix == expected:
                return tool, {}, variant_id

    if matching_tools:
        return matching_tools[0], {}, variant_id

    return None, {}, variant_id


async def run_deployed_compatibility_audit(
    endpoint_url: str,
    registry_path: Path,
    template_path: Path,
    output_path: Path,
    run_index: int = 0,
) -> DeployedCompatibilityReport:
    registry: RegistryDocument = _load_registry_document(registry_path)
    deployment = load_deployment_config(template_path)
    template_assignments = deployment.server_route_assignments()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    client = McpHttpClient(endpoint_url)
    try:
        route_tools: dict[str, list[DeployedToolDefinition]] = {}
        tier_status_map: dict[str, TierTransportStatus] = {}

        for fn in deployment.route_functions():
            route_prefix = fn.route_prefix or ""
            display_group = route_prefix or "root"
            status = TierTransportStatus(
                tier=fn.source_tier or display_group,
                logical_id=fn.logical_id,
                function_name=fn.function_name,
                route_prefix=fn.route_prefix,
                deployment_mode=fn.deployment_mode or deployment.deployment_mode,
                source_tier=fn.source_tier,
                server_slug=fn.server_slug,
            )

            head_result = await client.mcp_head(route_prefix)
            status.head_status = int(head_result["status"])
            if head_result.get("error"):
                status.error = str(head_result["error"])

            session = await client.mcp_initialize_session(route_prefix)
            init_result = session["initialize"]
            notify_result = session["initialized_notification"]
            status.initialize_status = int(init_result["status"])
            status.initialized_notification_status = int(notify_result["status"])
            session_id = session.get("session_id")
            if isinstance(session_id, str) and session_id:
                status.session_id = session_id

            list_result = await client.mcp_list_tools(route_prefix, session_id=status.session_id)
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

            route_tools[route_prefix] = tools
            tier_status_map[route_prefix] = status

        results: list[DeployedCompatibilityResult] = []
        for entry in registry.servers:
            route_prefix = template_assignments.get(entry.slug)
            if route_prefix is None:
                results.append(
                    DeployedCompatibilityResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        status="not_deployed",
                        error=f"Server not assigned in {template_path}",
                        notes=entry.notes,
                    )
                )
                continue

            transport_status = tier_status_map[route_prefix]
            tools = route_tools[route_prefix]
            server_tools = [
                tool
                for tool in tools
                if _tool_matches_entry(entry, tool)
            ]

            if transport_status.list_status != 200:
                results.append(
                    DeployedCompatibilityResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        tier=transport_status.tier,
                        listed=False,
                        status="tier_list_failed",
                        error=transport_status.error or "tools/list failed for tier",
                        notes=entry.notes,
                    )
                )
                continue

            listed_names = [tool.name for tool in server_tools]
            probe_tool, payload, probe_variant_id = _tier_probe_tool(entry, tools, run_index=run_index)
            if probe_tool is None:
                results.append(
                    DeployedCompatibilityResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        tier=transport_status.tier,
                        listed=bool(server_tools),
                        listed_tools=listed_names,
                        probe_variant_id=probe_variant_id,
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
                route_prefix,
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
            reported_duration_ms = _extract_reported_duration_ms(body if isinstance(body, dict) else None)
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
                    tier=transport_status.tier,
                    listed=bool(server_tools),
                    listed_tools=listed_names,
                    probe_variant_id=probe_variant_id,
                    probe_tool=probe_tool.name,
                    probe_payload=payload,
                    probe_http_status=int(call_result["status"]),
                    probe_duration_ms=float(call_result["t_total_ms"]),
                    probe_reported_duration_ms=reported_duration_ms,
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
            deployment_mode=deployment.deployment_mode,
            run_index=run_index,
            registry_path=str(registry_path),
            template_path=str(template_path),
            endpoint_url=endpoint_url,
            total_servers=len(results),
            status_counts=dict(sorted(counts.items(), key=lambda kv: kv[0])),
            tier_transport=[tier_status_map[fn.route_prefix or ""] for fn in deployment.route_functions()],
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
    run_index: int = 0,
) -> DeployedCompatibilityReport:
    return asyncio.run(
        run_deployed_compatibility_audit(
            endpoint_url=endpoint_url,
            registry_path=registry_path,
            template_path=template_path,
            output_path=output_path,
            run_index=run_index,
        )
    )

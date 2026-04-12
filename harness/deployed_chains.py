from __future__ import annotations

import asyncio
import json
import shutil
import statistics
import subprocess
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from harness.client import McpHttpClient
from harness.compatibility_audit import RegistryDocument, ServerRegistryEntry, _load_registry_document
from harness.deployment_config import load_deployment_config
from harness.deployed_compatibility import (
    DeployedToolDefinition,
    _extract_tools,
    _tier_probe_tool,
    _tool_matches_entry,
)


class ScenarioStepSpec(BaseModel):
    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    save_as: str | None = None


class ChainScenarioVariant(BaseModel):
    id: str
    steps: list[ScenarioStepSpec] = Field(default_factory=list)


class ScenarioStepResult(BaseModel):
    index: int
    requested_tool_name: str
    resolved_tool_name: str | None = None
    arguments: dict[str, Any] = Field(default_factory=dict)
    attempt_count: int = 1
    request_bytes: int | None = None
    response_bytes: int | None = None
    http_status: int | None = None
    duration_ms: float | None = None
    server_duration_ms: float | None = None
    reported_duration_ms: float | None = None
    status: str
    rpc_error_code: int | None = None
    rpc_error_message: str | None = None
    content_preview: str | None = None
    extracted_summary: dict[str, Any] | list[Any] | str | None = None
    error: str | None = None


class ServerChainResult(BaseModel):
    id: int
    slug: str
    display_name: str
    tier: str | None = None
    mode: str
    scenario_name: str | None = None
    probe_variant_id: str | None = None
    chain_variant_id: str | None = None
    listed_tools: list[str] = Field(default_factory=list)
    status: str
    steps: list[ScenarioStepResult] = Field(default_factory=list)
    error: str | None = None
    notes: str | None = None


class LambdaFunctionConfig(BaseModel):
    tier: str
    logical_id: str | None = None
    function_name: str
    log_group_name: str
    route_prefix: str | None = None
    deployment_mode: str | None = None
    source_tier: str | None = None
    server_slug: str | None = None
    configured_memory_mb: int | None = None
    configured_timeout_s: int | None = None


class LambdaInvocationMetrics(BaseModel):
    tier: str
    function_name: str
    log_group_name: str
    region: str
    start_time: str
    end_time: str
    configured_memory_mb: int | None = None
    samples: int = 0
    duration_avg_ms: float | None = None
    duration_max_ms: float | None = None
    billed_duration_avg_ms: float | None = None
    billed_duration_max_ms: float | None = None
    max_memory_used_avg_mb: float | None = None
    max_memory_used_max_mb: float | None = None
    init_duration_avg_ms: float | None = None
    init_duration_max_ms: float | None = None
    peak_memory_utilization_pct: float | None = None
    error: str | None = None


class DeployedChainReport(BaseModel):
    generated_at: str
    started_at: str | None = None
    finished_at: str | None = None
    deployment_mode: str | None = None
    run_index: int = 0
    endpoint_url: str
    registry_path: str
    template_path: str
    mode: str
    total_servers: int
    status_counts: dict[str, int]
    lambda_functions: list[LambdaFunctionConfig] = Field(default_factory=list)
    lambda_metrics: list[LambdaInvocationMetrics] = Field(default_factory=list)
    lambda_metrics_enabled: bool = False
    results: list[ServerChainResult]


CHAIN_SCENARIOS: dict[str, list[ChainScenarioVariant]] = {
    "arxiv-mcp-server": [
        ChainScenarioVariant(
            id="transformer_architecture",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_papers",
                    arguments={"query": "transformer architecture", "max_results": 3},
                    save_as="search",
                ),
                ScenarioStepSpec(
                    tool_name="download_paper",
                    arguments={"paper_id": "$search.0.paper_id"},
                    save_as="download",
                ),
                ScenarioStepSpec(
                    tool_name="read_paper",
                    arguments={"paper_id": "$download.paper_id"},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="vision_transformer",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_papers",
                    arguments={"query": "vision transformer", "max_results": 3},
                    save_as="search",
                ),
                ScenarioStepSpec(
                    tool_name="download_paper",
                    arguments={"paper_id": "$search.0.paper_id"},
                    save_as="download",
                ),
                ScenarioStepSpec(
                    tool_name="read_paper",
                    arguments={"paper_id": "$download.paper_id"},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="reinforcement_learning",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_papers",
                    arguments={"query": "reinforcement learning", "max_results": 3},
                    save_as="search",
                ),
                ScenarioStepSpec(
                    tool_name="download_paper",
                    arguments={"paper_id": "$search.0.paper_id"},
                    save_as="download",
                ),
                ScenarioStepSpec(
                    tool_name="read_paper",
                    arguments={"paper_id": "$download.paper_id"},
                ),
            ],
        ),
    ],
    "mcp-hn": [
        ChainScenarioVariant(
            id="llm_story",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_stories",
                    arguments={"query": "llm", "num_results": 3},
                    save_as="stories",
                ),
                ScenarioStepSpec(
                    tool_name="get_story_info",
                    arguments={"story_id": "$stories.0.id"},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="rust_story",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_stories",
                    arguments={"query": "rust", "num_results": 3},
                    save_as="stories",
                ),
                ScenarioStepSpec(
                    tool_name="get_story_info",
                    arguments={"story_id": "$stories.0.id"},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="database_story",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_stories",
                    arguments={"query": "database", "num_results": 3},
                    save_as="stories",
                ),
                ScenarioStepSpec(
                    tool_name="get_story_info",
                    arguments={"story_id": "$stories.0.id"},
                ),
            ],
        ),
    ],
    "wikipedia-mcp": [
        ChainScenarioVariant(
            id="machine_learning_summary",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_wikipedia",
                    arguments={"query": "machine learning"},
                    save_as="search",
                ),
                ScenarioStepSpec(
                    tool_name="get_summary",
                    arguments={"title": "$search.results.0.title"},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="transformer_summary",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_wikipedia",
                    arguments={"query": "transformer deep learning"},
                    save_as="search",
                ),
                ScenarioStepSpec(
                    tool_name="get_summary",
                    arguments={"title": "$search.results.0.title"},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="computer_vision_summary",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_wikipedia",
                    arguments={"query": "computer vision"},
                    save_as="search",
                ),
                ScenarioStepSpec(
                    tool_name="get_summary",
                    arguments={"title": "$search.results.0.title"},
                ),
            ],
        ),
    ],
    "steam-mcp": [
        ChainScenarioVariant(
            id="dota2_activity",
            steps=[
                ScenarioStepSpec(
                    tool_name="getCurrentPlayers",
                    arguments={"appid": 570},
                    save_as="players",
                ),
                ScenarioStepSpec(
                    tool_name="getGameNews",
                    arguments={"appid": 570, "count": 2, "maxlength": 200},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="cs2_activity",
            steps=[
                ScenarioStepSpec(
                    tool_name="getCurrentPlayers",
                    arguments={"appid": 730},
                    save_as="players",
                ),
                ScenarioStepSpec(
                    tool_name="getGameNews",
                    arguments={"appid": 730, "count": 2, "maxlength": 200},
                ),
            ],
        ),
    ],
    "paper-search-mcp": [
        ChainScenarioVariant(
            id="transformer_attention",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_papers",
                    arguments={"query": "transformer attention mechanism", "max_results_per_source": 3},
                    save_as="papers",
                ),
            ],
        ),
        ChainScenarioVariant(
            id="rag_search",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_papers",
                    arguments={"query": "retrieval augmented generation", "max_results_per_source": 3},
                    save_as="papers",
                ),
            ],
        ),
        ChainScenarioVariant(
            id="diffusion_models",
            steps=[
                ScenarioStepSpec(
                    tool_name="search_papers",
                    arguments={"query": "diffusion models image generation", "max_results_per_source": 3},
                    save_as="papers",
                ),
            ],
        ),
    ],
    "nasa-mcp": [
        ChainScenarioVariant(
            id="apod_epic_natural",
            steps=[
                ScenarioStepSpec(
                    tool_name="get_astronomy_picture_of_day",
                    arguments={},
                    save_as="apod",
                ),
                ScenarioStepSpec(
                    tool_name="get_epic_dates",
                    arguments={"collection": "natural"},
                ),
            ],
        ),
        ChainScenarioVariant(
            id="apod_epic_enhanced",
            steps=[
                ScenarioStepSpec(
                    tool_name="get_astronomy_picture_of_day",
                    arguments={"thumbs": True},
                    save_as="apod",
                ),
                ScenarioStepSpec(
                    tool_name="get_epic_dates",
                    arguments={"collection": "enhanced"},
                ),
            ],
        ),
    ],
}


def _select_chain_variant(slug: str, run_index: int = 0) -> tuple[list[ScenarioStepSpec], str | None]:
    variants = CHAIN_SCENARIOS.get(slug, [])
    if not variants:
        return [], None

    selected = variants[run_index % len(variants)]
    return [step.model_copy(deep=True) for step in selected.steps], selected.id


def _parse_lambda_functions(template_path: Path) -> list[LambdaFunctionConfig]:
    deployment = load_deployment_config(template_path)
    configs: list[LambdaFunctionConfig] = []
    for fn in deployment.route_functions():
        if not fn.function_name:
            continue
        configs.append(
            LambdaFunctionConfig(
                tier=fn.source_tier or fn.route_prefix or "root",
                logical_id=fn.logical_id,
                function_name=fn.function_name,
                log_group_name=f"/aws/lambda/{fn.function_name}",
                route_prefix=fn.route_prefix,
                deployment_mode=fn.deployment_mode or deployment.deployment_mode,
                source_tier=fn.source_tier,
                server_slug=fn.server_slug,
                configured_memory_mb=fn.configured_memory_mb,
                configured_timeout_s=fn.configured_timeout_s,
            )
        )
    return configs


def _run_aws_json(command: list[str]) -> dict[str, Any]:
    completed = subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
        check=False,
    )
    if completed.returncode != 0:
        stderr = completed.stderr.strip()
        stdout = completed.stdout.strip()
        detail = stderr or stdout or f"exit code {completed.returncode}"
        raise RuntimeError(detail)
    try:
        data = json.loads(completed.stdout or "{}")
    except json.JSONDecodeError as error:
        raise RuntimeError(f"Invalid JSON from AWS CLI: {error}") from error
    if not isinstance(data, dict):
        raise RuntimeError("AWS CLI returned non-object JSON")
    return data


def _parse_report_line(message: str) -> dict[str, float]:
    patterns = {
        "duration_ms": r"Duration:\s*([0-9.]+)\s*ms",
        "billed_duration_ms": r"Billed Duration:\s*([0-9.]+)\s*ms",
        "memory_size_mb": r"Memory Size:\s*([0-9.]+)\s*MB",
        "max_memory_used_mb": r"Max Memory Used:\s*([0-9.]+)\s*MB",
        "init_duration_ms": r"Init Duration:\s*([0-9.]+)\s*ms",
    }
    parsed: dict[str, float] = {}
    for key, pattern in patterns.items():
        match = re.search(pattern, message)
        if match:
            parsed[key] = float(match.group(1))
    return parsed


def _mean_or_none(values: list[float]) -> float | None:
    return round(statistics.mean(values), 3) if values else None


def _max_or_none(values: list[float]) -> float | None:
    return round(max(values), 3) if values else None


def _collect_lambda_metrics(
    lambda_functions: list[LambdaFunctionConfig],
    aws_region: str,
    started_at: datetime,
    finished_at: datetime,
) -> list[LambdaInvocationMetrics]:
    if shutil.which("aws") is None:
        return [
            LambdaInvocationMetrics(
                tier=config.tier,
                function_name=config.function_name,
                log_group_name=config.log_group_name,
                region=aws_region,
                start_time=started_at.isoformat(),
                end_time=finished_at.isoformat(),
                configured_memory_mb=config.configured_memory_mb,
                error="AWS CLI not found on PATH",
            )
            for config in lambda_functions
        ]

    start_ms = int(started_at.timestamp() * 1000)
    end_ms = int(finished_at.timestamp() * 1000)
    metrics: list[LambdaInvocationMetrics] = []

    for config in lambda_functions:
        metric = LambdaInvocationMetrics(
            tier=config.tier,
            function_name=config.function_name,
            log_group_name=config.log_group_name,
            region=aws_region,
            start_time=started_at.isoformat(),
            end_time=finished_at.isoformat(),
        )
        configured_memory = config.configured_memory_mb

        try:
            function_config = _run_aws_json(
                [
                    "aws",
                    "lambda",
                    "get-function-configuration",
                    "--function-name",
                    config.function_name,
                    "--region",
                    aws_region,
                    "--output",
                    "json",
                ]
            )
            memory_value = function_config.get("MemorySize")
            if isinstance(memory_value, int):
                configured_memory = memory_value
            timeout_value = function_config.get("Timeout")
            if isinstance(timeout_value, int):
                config.configured_timeout_s = timeout_value
        except Exception as error:
            metric.error = f"Failed to fetch Lambda config: {error}"
            metric.configured_memory_mb = configured_memory
            metrics.append(metric)
            continue

        metric.configured_memory_mb = configured_memory

        try:
            logs_data = _run_aws_json(
                [
                    "aws",
                    "logs",
                    "filter-log-events",
                    "--log-group-name",
                    config.log_group_name,
                    "--start-time",
                    str(start_ms),
                    "--end-time",
                    str(end_ms),
                    "--filter-pattern",
                    "REPORT",
                    "--region",
                    aws_region,
                    "--output",
                    "json",
                ]
            )
        except Exception as error:
            metric.error = f"Failed to fetch CloudWatch REPORT lines: {error}"
            metrics.append(metric)
            continue

        events = logs_data.get("events")
        if not isinstance(events, list):
            metric.error = "AWS CLI did not return an events list"
            metrics.append(metric)
            continue

        durations: list[float] = []
        billed: list[float] = []
        max_memory: list[float] = []
        init_durations: list[float] = []

        for event in events:
            if not isinstance(event, dict):
                continue
            message = event.get("message")
            if not isinstance(message, str):
                continue
            parsed = _parse_report_line(message)
            if "duration_ms" in parsed:
                durations.append(parsed["duration_ms"])
            if "billed_duration_ms" in parsed:
                billed.append(parsed["billed_duration_ms"])
            if "max_memory_used_mb" in parsed:
                max_memory.append(parsed["max_memory_used_mb"])
            if "init_duration_ms" in parsed:
                init_durations.append(parsed["init_duration_ms"])

        metric.samples = len(durations)
        metric.duration_avg_ms = _mean_or_none(durations)
        metric.duration_max_ms = _max_or_none(durations)
        metric.billed_duration_avg_ms = _mean_or_none(billed)
        metric.billed_duration_max_ms = _max_or_none(billed)
        metric.max_memory_used_avg_mb = _mean_or_none(max_memory)
        metric.max_memory_used_max_mb = _max_or_none(max_memory)
        metric.init_duration_avg_ms = _mean_or_none(init_durations)
        metric.init_duration_max_ms = _max_or_none(init_durations)
        if configured_memory and metric.max_memory_used_max_mb is not None:
            metric.peak_memory_utilization_pct = round(
                (metric.max_memory_used_max_mb / configured_memory) * 100.0,
                2,
            )

        metrics.append(metric)

    return metrics


def _resolve_tool_for_server(
    entry: ServerRegistryEntry,
    requested_tool_name: str,
    tier_tools: list[DeployedToolDefinition],
) -> DeployedToolDefinition | None:
    for tool in tier_tools:
        if not _tool_matches_entry(entry, tool, requested_tool_name):
            continue
        if tool.name == requested_tool_name:
            return tool
        if tool.name == entry.slug:
            return tool
        suffix = tool.name.split("__", 1)[1] if "__" in tool.name else tool.name
        if suffix == requested_tool_name or tool.legacy_name == f"{entry.slug}/{requested_tool_name}":
            return tool
    return None


def _is_transient_transport_failure(call_result: dict[str, Any]) -> bool:
    status = int(call_result.get("status", 0) or 0)
    if status in {502, 503, 504}:
        return True
    error = call_result.get("error")
    if not isinstance(error, str):
        return False
    lowered = error.lower()
    transient_markers = (
        "connection refused",
        "connection reset",
        "disconnect/reset before headers",
        "remote connection failure",
        "transport failure",
        "timeout",
    )
    return any(marker in lowered for marker in transient_markers)


async def _call_tool_with_retries(
    client: McpHttpClient,
    tier: str,
    tool_name: str,
    arguments: dict[str, Any],
    session_id: str | None,
    rpc_id: int,
    max_attempts: int = 2,
) -> tuple[dict[str, Any], int]:
    attempts = 0
    last_result: dict[str, Any] | None = None
    while attempts < max_attempts:
        attempts += 1
        last_result = await client.mcp_call_tool(
            tier,
            tool_name,
            arguments,
            session_id=session_id,
            rpc_id=rpc_id,
        )
        if attempts >= max_attempts or not _is_transient_transport_failure(last_result):
            return last_result, attempts
        await asyncio.sleep(0.25)
    return last_result or {}, attempts


def _extract_text_result(call_result: dict[str, Any]) -> str | None:
    body = call_result.get("json")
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
    return text if isinstance(text, str) else None


def _parse_text_payload(text: str | None) -> dict[str, Any] | list[Any] | str | None:
    if text is None:
        return None
    try:
        value = json.loads(text)
        if isinstance(value, (dict, list, str, int, float, bool)) or value is None:
            return value
    except json.JSONDecodeError:
        return text
    return text


def _preview(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value[:1000]
    return json.dumps(value, ensure_ascii=True)[:1000]


def _summary(value: Any) -> dict[str, Any] | list[Any] | str | None:
    if isinstance(value, list):
        return value[:3]
    if isinstance(value, dict):
        keys = list(value.keys())[:10]
        return {key: value[key] for key in keys}
    if isinstance(value, str):
        return value[:300]
    return None


def _extract_reported_duration_ms(payload: Any) -> float | None:
    if not isinstance(payload, dict):
        return None
    duration_value = payload.get("duration_ms")
    if isinstance(duration_value, (int, float)):
        return float(duration_value)
    return None


def _detect_application_error(payload: Any) -> str | None:
    if payload is None:
        return "Tool returned no structured content"

    if isinstance(payload, str):
        lowered = payload.lower()
        error_markers = (
            "mcp error",
            "input validation error",
            "request failed with status code",
            "fatal error",
            "server error",
            "not set",
        )
        if any(marker in lowered for marker in error_markers):
            return payload[:500]
        return None

    if isinstance(payload, dict):
        error_value = payload.get("error")
        if isinstance(error_value, str) and error_value.strip():
            message = payload.get("message")
            if isinstance(message, str) and message.strip():
                return f"{error_value}: {message}"
            return error_value

        message = payload.get("message")
        if isinstance(message, str):
            lowered = message.lower()
            if "request failed with status code" in lowered or lowered.startswith("http "):
                return message

        status = payload.get("status")
        if isinstance(status, str) and status.lower() in {"failed", "failure", "error"}:
            return json.dumps(payload, ensure_ascii=True)[:500]

    return None


def _lookup_path(root: Any, path: str) -> Any:
    current = root
    for token in path.split("."):
        if token == "":
            continue
        if isinstance(current, list):
            current = current[int(token)]
            continue
        if isinstance(current, dict):
            if token not in current:
                raise KeyError(token)
            current = current[token]
            continue
        raise KeyError(token)
    return current


def _resolve_refs(value: Any, context: dict[str, Any]) -> Any:
    if isinstance(value, str) and value.startswith("$"):
        ref = value[1:]
        alias, _, path = ref.partition(".")
        if alias not in context:
            raise KeyError(f"Unknown reference alias: {alias}")
        root = context[alias]
        return _lookup_path(root, path) if path else root
    if isinstance(value, dict):
        return {key: _resolve_refs(item, context) for key, item in value.items()}
    if isinstance(value, list):
        return [_resolve_refs(item, context) for item in value]
    return value


def _fallback_probe_steps(
    entry: ServerRegistryEntry,
    tier_tools: list[DeployedToolDefinition],
    run_index: int = 0,
) -> tuple[list[ScenarioStepSpec], str, str | None]:
    probe_tool, payload, probe_variant_id = _tier_probe_tool(entry, tier_tools, run_index=run_index)
    if probe_tool is None:
        return [], "none", probe_variant_id

    suffix = probe_tool.name.split("__", 1)[1] if "__" in probe_tool.name else probe_tool.name
    return [ScenarioStepSpec(tool_name=suffix, arguments=payload)], "probe", probe_variant_id


async def _list_tools_for_tier(client: McpHttpClient, tier: str) -> list[DeployedToolDefinition]:
    session = await client.mcp_initialize_session(tier)
    session_id = session.get("session_id")
    list_result = await client.mcp_list_tools(tier, session_id=session_id if isinstance(session_id, str) else None)
    return _extract_tools(list_result)


async def run_deployed_chain_report(
    endpoint_url: str,
    registry_path: Path,
    template_path: Path,
    output_path: Path,
    mode: str = "auto",
    include_servers: list[str] | None = None,
    lambda_metrics: bool = False,
    aws_region: str = "us-east-1",
    run_index: int = 0,
) -> DeployedChainReport:
    started_at = datetime.now(timezone.utc)
    registry: RegistryDocument = _load_registry_document(registry_path)
    deployment = load_deployment_config(template_path)
    assignments = deployment.server_route_assignments()
    route_function_map = {fn.route_prefix or "": fn for fn in deployment.route_functions()}
    lambda_functions = _parse_lambda_functions(template_path)
    include_filter = {item.strip() for item in include_servers or [] if item.strip()}
    output_path.parent.mkdir(parents=True, exist_ok=True)

    client = McpHttpClient(endpoint_url)
    try:
        route_tools = {
            fn.route_prefix or "": await _list_tools_for_tier(client, fn.route_prefix or "")
            for fn in deployment.route_functions()
        }

        results: list[ServerChainResult] = []
        for entry in registry.servers:
            if include_filter and entry.slug not in include_filter:
                continue

            route_prefix = assignments.get(entry.slug)
            if route_prefix is None:
                results.append(
                    ServerChainResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        mode=mode,
                        status="not_deployed",
                        error=f"Server not assigned in {template_path}",
                        notes=entry.notes,
                    )
                )
                continue

            function_config = route_function_map.get(route_prefix or "")
            display_group = (
                function_config.source_tier
                if function_config and function_config.source_tier
                else (route_prefix or "root")
            )
            tools = route_tools[route_prefix]
            listed_tools = [
                tool.name
                for tool in tools
                if _tool_matches_entry(entry, tool)
            ]

            probe_variant_id: str | None = None
            chain_variant_id: str | None = None
            if mode == "probe":
                steps, scenario_name, probe_variant_id = _fallback_probe_steps(entry, tools, run_index=run_index)
            elif mode == "chain":
                steps, chain_variant_id = _select_chain_variant(entry.slug, run_index=run_index)
                scenario_name = "chain" if steps else "none"
            else:
                if entry.slug in CHAIN_SCENARIOS:
                    steps, chain_variant_id = _select_chain_variant(entry.slug, run_index=run_index)
                    scenario_name = "chain"
                else:
                    steps, scenario_name, probe_variant_id = _fallback_probe_steps(entry, tools, run_index=run_index)

            if not steps:
                results.append(
                    ServerChainResult(
                        id=entry.id,
                        slug=entry.slug,
                        display_name=entry.display_name,
                        tier=display_group,
                        mode=mode,
                        scenario_name=scenario_name,
                        probe_variant_id=probe_variant_id,
                        chain_variant_id=chain_variant_id,
                        listed_tools=listed_tools,
                        status="no_scenario",
                        error="No chain scenario or probe tool available",
                        notes=entry.notes,
                    )
                )
                continue

            session = await client.mcp_initialize_session(route_prefix)
            session_id = session.get("session_id")
            session_value = session_id if isinstance(session_id, str) else None

            context: dict[str, Any] = {}
            step_results: list[ScenarioStepResult] = []
            server_status = "scenario_pass"
            server_error: str | None = None

            for index, step in enumerate(steps):
                tool_def = _resolve_tool_for_server(entry, step.tool_name, tools)
                resolved_args: dict[str, Any]
                try:
                    resolved_args = _resolve_refs(step.arguments, context)
                    if not isinstance(resolved_args, dict):
                        raise ValueError("Resolved arguments must be an object")
                except Exception as error:
                    server_status = "scenario_fail"
                    server_error = f"Argument resolution failed for step {index + 1}: {error}"
                    step_results.append(
                        ScenarioStepResult(
                            index=index,
                            requested_tool_name=step.tool_name,
                            status="resolve_fail",
                            error=str(error),
                        )
                    )
                    break

                if tool_def is None:
                    server_status = "scenario_fail"
                    server_error = f"Tool not listed for server: {step.tool_name}"
                    step_results.append(
                        ScenarioStepResult(
                            index=index,
                            requested_tool_name=step.tool_name,
                            arguments=resolved_args,
                            status="tool_missing",
                            error=server_error,
                        )
                    )
                    break

                call_result, attempt_count = await _call_tool_with_retries(
                    client=client,
                    tier=route_prefix,
                    tool_name=tool_def.name,
                    arguments=resolved_args,
                    session_id=session_value,
                    rpc_id=index + 10,
                )
                parsed_payload = _parse_text_payload(_extract_text_result(call_result))
                reported_duration_ms = _extract_reported_duration_ms(parsed_payload)

                rpc_error_code: int | None = None
                rpc_error_message: str | None = None
                step_status = "step_pass"
                step_error: str | None = None

                if int(call_result["status"]) != 200:
                    step_status = "http_fail"
                    step_error = str(call_result.get("error") or "Non-200 response")
                else:
                    body = call_result.get("json")
                    if isinstance(body, dict) and isinstance(body.get("error"), dict):
                        raw_error = body["error"]
                        rpc_error_code = raw_error.get("code") if isinstance(raw_error.get("code"), int) else None
                        rpc_error_message = (
                            raw_error.get("message") if isinstance(raw_error.get("message"), str) else None
                        )
                        step_status = "rpc_fail"
                        step_error = rpc_error_message or "RPC error"
                    else:
                        application_error = _detect_application_error(parsed_payload)
                        if application_error is not None:
                            step_status = "app_fail"
                            step_error = application_error

                step_results.append(
                    ScenarioStepResult(
                        index=index,
                        requested_tool_name=step.tool_name,
                        resolved_tool_name=tool_def.name,
                        arguments=resolved_args,
                        attempt_count=attempt_count,
                        request_bytes=int(call_result.get("request_bytes", 0)),
                        response_bytes=int(call_result.get("response_bytes", 0)),
                        http_status=int(call_result["status"]),
                        duration_ms=float(call_result["t_total_ms"]),
                        server_duration_ms=float(call_result.get("server_duration_ms", 0.0)),
                        reported_duration_ms=reported_duration_ms,
                        status=step_status,
                        rpc_error_code=rpc_error_code,
                        rpc_error_message=rpc_error_message,
                        content_preview=_preview(parsed_payload),
                        extracted_summary=_summary(parsed_payload),
                        error=step_error,
                    )
                )

                if step_status != "step_pass":
                    server_status = "scenario_fail"
                    server_error = step_error
                    break

                if step.save_as:
                    context[step.save_as] = parsed_payload

            results.append(
                ServerChainResult(
                    id=entry.id,
                    slug=entry.slug,
                    display_name=entry.display_name,
                    tier=display_group,
                    mode=mode,
                    scenario_name=scenario_name,
                    probe_variant_id=probe_variant_id,
                    chain_variant_id=chain_variant_id,
                    listed_tools=listed_tools,
                    status=server_status,
                    steps=step_results,
                    error=server_error,
                    notes=entry.notes,
                )
            )

        counts = Counter(item.status for item in results)
        finished_at = datetime.now(timezone.utc)
        lambda_metric_records = (
            _collect_lambda_metrics(
                lambda_functions=lambda_functions,
                aws_region=aws_region,
                started_at=started_at,
                finished_at=finished_at,
            )
            if lambda_metrics
            else []
        )
        report = DeployedChainReport(
            generated_at=finished_at.isoformat(),
            started_at=started_at.isoformat(),
            finished_at=finished_at.isoformat(),
            deployment_mode=deployment.deployment_mode,
            run_index=run_index,
            endpoint_url=endpoint_url,
            registry_path=str(registry_path),
            template_path=str(template_path),
            mode=mode,
            total_servers=len(results),
            status_counts=dict(sorted(counts.items(), key=lambda kv: kv[0])),
            lambda_functions=lambda_functions,
            lambda_metrics=lambda_metric_records,
            lambda_metrics_enabled=lambda_metrics,
            results=results,
        )
        output_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        return report
    finally:
        await client.close()


def run_deployed_chain_report_sync(
    endpoint_url: str,
    registry_path: Path,
    template_path: Path,
    output_path: Path,
    mode: str = "auto",
    include_servers: list[str] | None = None,
    lambda_metrics: bool = False,
    aws_region: str = "us-east-1",
    run_index: int = 0,
) -> DeployedChainReport:
    return asyncio.run(
        run_deployed_chain_report(
            endpoint_url=endpoint_url,
            registry_path=registry_path,
            template_path=template_path,
            output_path=output_path,
            mode=mode,
            include_servers=include_servers,
            lambda_metrics=lambda_metrics,
            aws_region=aws_region,
            run_index=run_index,
        )
    )

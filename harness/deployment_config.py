from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel, Field


class DeployedFunctionConfig(BaseModel):
    logical_id: str
    function_name: str | None = None
    route_prefix: str | None = None
    mcp_path: str | None = None
    health_path: str | None = None
    deployment_mode: str | None = None
    source_tier: str | None = None
    server_slug: str | None = None
    assigned_servers: list[str] = Field(default_factory=list)
    configured_memory_mb: int | None = None
    configured_timeout_s: int | None = None


class DeploymentConfig(BaseModel):
    template_path: str
    deployment_mode: str | None = None
    functions: list[DeployedFunctionConfig] = Field(default_factory=list)
    global_timeout_s: int | None = None

    def server_route_assignments(self) -> dict[str, str]:
        assignments: dict[str, str] = {}
        for fn in self.functions:
            if fn.route_prefix is None:
                continue
            for slug in fn.assigned_servers:
                assignments[slug] = fn.route_prefix
        return assignments

    def route_functions(self) -> list[DeployedFunctionConfig]:
        return [fn for fn in self.functions if fn.route_prefix is not None]


def _normalize_route_prefix(path: str) -> str | None:
    normalized = path.strip().strip('"').strip("'")
    if not normalized.startswith("/"):
        return None
    if normalized == "/mcp":
        return ""
    if normalized.endswith("/mcp"):
        prefix = normalized[: -len("/mcp")]
        return prefix.lstrip("/")
    return None


def load_deployment_config(template_path: Path) -> DeploymentConfig:
    content = template_path.read_text(encoding="utf-8")
    lines = content.splitlines()
    global_timeout_match = re.search(r"(?m)^    Timeout:\s*(\d+)\s*$", content)
    global_timeout = int(global_timeout_match.group(1)) if global_timeout_match else None

    function_pattern = re.compile(r"^  ([A-Za-z0-9]+Function):\s*$")
    function_name_pattern = re.compile(r'^\s*FunctionName:\s*"?([A-Za-z0-9._-]+)"?\s*$')
    memory_pattern = re.compile(r"^\s*MemorySize:\s*(\d+)\s*$")
    timeout_pattern = re.compile(r"^\s*Timeout:\s*(\d+)\s*$")
    mcp_pattern = re.compile(r'^\s*MCP_SERVERS:\s*"([^"]*)"\s*$')
    path_pattern = re.compile(r"^\s*Path:\s*([^\s]+)\s*$")
    deployment_mode_pattern = re.compile(r'^\s*DEPLOYMENT_MODE:\s*"?([A-Za-z0-9._-]+)"?\s*$')
    tier_pattern = re.compile(r'^\s*TIER:\s*"?([A-Za-z0-9._-]+)"?\s*$')
    server_slug_pattern = re.compile(r'^\s*SERVER_SLUG:\s*"?([A-Za-z0-9._-]+)"?\s*$')

    functions: list[DeployedFunctionConfig] = []
    current: DeployedFunctionConfig | None = None
    deployment_mode: str | None = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            if current.configured_timeout_s is None:
                current.configured_timeout_s = global_timeout
            functions.append(current)
        current = None

    for line in lines:
        function_match = function_pattern.match(line)
        if function_match:
            flush()
            current = DeployedFunctionConfig(logical_id=function_match.group(1))
            continue

        if current and line.startswith("  ") and not line.startswith("    "):
            flush()
            continue

        if current is None:
            continue

        if (match := function_name_pattern.match(line)) is not None:
            current.function_name = match.group(1)
            continue
        if (match := deployment_mode_pattern.match(line)) is not None:
            current.deployment_mode = match.group(1)
            deployment_mode = deployment_mode or current.deployment_mode
            continue
        if (match := tier_pattern.match(line)) is not None:
            current.source_tier = match.group(1)
            continue
        if (match := server_slug_pattern.match(line)) is not None:
            current.server_slug = match.group(1)
            continue
        if (match := memory_pattern.match(line)) is not None:
            current.configured_memory_mb = int(match.group(1))
            continue
        if (match := timeout_pattern.match(line)) is not None and line.startswith("      "):
            current.configured_timeout_s = int(match.group(1))
            continue
        if (match := mcp_pattern.match(line)) is not None:
            assigned_servers: list[str] = []
            for spec in match.group(1).split(","):
                part = spec.strip()
                if not part:
                    continue
                server_name = part.split(":", 1)[0].strip()
                if server_name:
                    assigned_servers.append(server_name)
            current.assigned_servers = assigned_servers
            continue
        if (match := path_pattern.match(line)) is not None:
            raw_path = match.group(1).strip()
            route_prefix = _normalize_route_prefix(raw_path)
            if route_prefix is not None:
                if current.route_prefix is None or current.route_prefix == "":
                    current.route_prefix = route_prefix
                    current.mcp_path = raw_path
            elif raw_path.endswith("/health") and current.health_path is None:
                current.health_path = raw_path

    flush()
    return DeploymentConfig(
        template_path=str(template_path),
        deployment_mode=deployment_mode or "tiered",
        functions=functions,
        global_timeout_s=global_timeout,
    )

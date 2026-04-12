from __future__ import annotations

import asyncio
import json
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from harness.local_runner import list_local_tools, run_local_test
from harness.models import ToolCall


class ProbeSpec(BaseModel):
    id: str | None = None
    tool_name: str | None = None
    arguments: dict[str, object] = Field(default_factory=dict)


class ServerRegistryEntry(BaseModel):
    id: int
    slug: str
    display_name: str
    category: str
    domain: str
    tool_count: int
    repo_url: str
    repo_dir: str
    runtime: str
    deploy_target: str
    start_commands: list[str] = Field(default_factory=list)
    build_commands: list[str] = Field(default_factory=list)
    required_env: list[str] = Field(default_factory=list)
    expected_tools: list[str] = Field(default_factory=list)
    probe: ProbeSpec = Field(default_factory=ProbeSpec)
    probe_variants: list[ProbeSpec] = Field(default_factory=list)
    notes: str | None = None


class RegistryDocument(BaseModel):
    version: int = 1
    servers: list[ServerRegistryEntry]


class CompatibilityResult(BaseModel):
    id: int
    slug: str
    display_name: str
    repo_present: bool
    required_env_missing: list[str] = Field(default_factory=list)
    selected_command: str | None = None
    available_tools: list[str] = Field(default_factory=list)
    probe_tool: str | None = None
    probe_status_code: int | None = None
    probe_duration_ms: float | None = None
    status: str
    error: str | None = None


class CompatibilityReport(BaseModel):
    generated_at: str
    registry_path: str
    total_servers: int
    status_counts: dict[str, int]
    results: list[CompatibilityResult]


def _load_registry_document(path: Path) -> RegistryDocument:
    text = path.read_text(encoding="utf-8")
    raw: dict[str, Any]
    try:
        parsed = json.loads(text)
        if not isinstance(parsed, dict):
            raise ValueError("Registry root must be an object")
        raw = parsed
    except json.JSONDecodeError:
        try:
            import yaml  # type: ignore[import-not-found]
        except ImportError as exc:
            raise RuntimeError(
                "Registry is not valid JSON and PyYAML is not installed. "
                "Install pyyaml or keep servers/registry.yaml JSON-compatible."
            ) from exc
        parsed_yaml = yaml.safe_load(text)
        if not isinstance(parsed_yaml, dict):
            raise ValueError("Registry root must be an object")
        raw = parsed_yaml
    return RegistryDocument.model_validate(raw)


def _pick_probe_tool(entry: ServerRegistryEntry, available_tools: list[str], run_index: int = 0) -> str | None:
    selected_probe, _ = select_probe_variant(entry, run_index=run_index)
    if selected_probe and selected_probe.tool_name and selected_probe.tool_name in available_tools:
        return selected_probe.tool_name
    if entry.probe.tool_name and entry.probe.tool_name in available_tools:
        return entry.probe.tool_name
    for expected in entry.expected_tools:
        if expected in available_tools:
            return expected
    if available_tools:
        return available_tools[0]
    return None


def get_probe_variants(entry: ServerRegistryEntry) -> list[ProbeSpec]:
    if entry.probe_variants:
        return entry.probe_variants
    if entry.probe.tool_name is not None or entry.probe.arguments:
        return [entry.probe]
    return []


def select_probe_variant(entry: ServerRegistryEntry, run_index: int = 0) -> tuple[ProbeSpec | None, str | None]:
    variants = get_probe_variants(entry)
    if not variants:
        return None, None
    selected = variants[run_index % len(variants)]
    variant_index = run_index % len(variants)
    variant_id = selected.id or f"variant_{variant_index + 1}"
    return selected, variant_id


async def _resolve_command(
    entry: ServerRegistryEntry, timeout_s: float
) -> tuple[str | None, list[str], str | None]:
    if not entry.start_commands:
        return None, [], "No start commands configured"

    errors: list[str] = []
    for command in entry.start_commands:
        tools, error = await list_local_tools(command, timeout_s=timeout_s)
        if error is None:
            return command, tools, None
        errors.append(f"{command}: {error}")

    return None, [], "; ".join(errors)


async def run_compatibility_audit(
    registry_path: Path,
    output_path: Path,
    probe_logs_dir: Path,
    timeout_s: float = 25.0,
    run_index: int = 0,
) -> CompatibilityReport:
    registry = _load_registry_document(registry_path)
    probe_logs_dir.mkdir(parents=True, exist_ok=True)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    results: list[CompatibilityResult] = []

    for entry in registry.servers:
        repo_path = Path("servers") / entry.repo_dir
        repo_present = repo_path.exists()
        missing_env = [name for name in entry.required_env if not os.environ.get(name)]

        if not repo_present:
            results.append(
                CompatibilityResult(
                    id=entry.id,
                    slug=entry.slug,
                    display_name=entry.display_name,
                    repo_present=False,
                    required_env_missing=missing_env,
                    status="not_cloned",
                    error=f"Missing repo directory: {repo_path}",
                )
            )
            continue

        command, available_tools, command_error = await _resolve_command(entry, timeout_s=timeout_s)
        if not command:
            results.append(
                CompatibilityResult(
                    id=entry.id,
                    slug=entry.slug,
                    display_name=entry.display_name,
                    repo_present=True,
                    required_env_missing=missing_env,
                    status="runtime_unavailable",
                    error=command_error,
                )
            )
            continue

        selected_probe, _ = select_probe_variant(entry, run_index=run_index)
        probe_tool = _pick_probe_tool(entry, available_tools, run_index=run_index)
        if not probe_tool:
            results.append(
                CompatibilityResult(
                    id=entry.id,
                    slug=entry.slug,
                    display_name=entry.display_name,
                    repo_present=True,
                    required_env_missing=missing_env,
                    selected_command=command,
                    available_tools=available_tools,
                    status="no_tools_exposed",
                )
            )
            continue

        payload: dict[str, object]
        if selected_probe and selected_probe.tool_name and probe_tool == selected_probe.tool_name:
            payload = dict(selected_probe.arguments)
        elif entry.probe.tool_name and probe_tool == entry.probe.tool_name:
            payload = dict(entry.probe.arguments)
        else:
            payload = {}

        records = await run_local_test(
            server_name=entry.slug,
            server_command=command,
            tool_calls=[
                ToolCall(
                    server_name=entry.slug,
                    tool_name=probe_tool,
                    payload=payload,
                    tier_hypothesis="medium",
                )
            ],
            output_path=probe_logs_dir / f"{entry.slug}.jsonl",
        )
        record = records[0]
        status = "probe_pass" if record.status == 200 else "probe_fail"

        results.append(
            CompatibilityResult(
                id=entry.id,
                slug=entry.slug,
                display_name=entry.display_name,
                repo_present=True,
                required_env_missing=missing_env,
                selected_command=command,
                available_tools=available_tools,
                probe_tool=probe_tool,
                probe_status_code=record.status,
                probe_duration_ms=record.t_total_ms,
                status=status,
                error=record.error,
            )
        )

    counts = Counter(item.status for item in results)
    report = CompatibilityReport(
        generated_at=datetime.now(timezone.utc).isoformat(),
        registry_path=str(registry_path),
        total_servers=len(results),
        status_counts=dict(sorted(counts.items(), key=lambda kv: kv[0])),
        results=results,
    )
    output_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
    return report


def run_compatibility_audit_sync(
    registry_path: Path,
    output_path: Path,
    probe_logs_dir: Path,
    timeout_s: float = 25.0,
    run_index: int = 0,
) -> CompatibilityReport:
    return asyncio.run(
        run_compatibility_audit(
            registry_path=registry_path,
            output_path=output_path,
            probe_logs_dir=probe_logs_dir,
            timeout_s=timeout_s,
            run_index=run_index,
        )
    )

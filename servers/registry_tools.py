from __future__ import annotations

import argparse
import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any


POC_SLUGS: tuple[str, ...] = (
    "fruityvice-mcp",
    "math-mcp",
    "call-for-papers-mcp",
    "mcp-hn",
    "hugeicons-mcp-server",
    "movie-recommender-mcp",
    "time-mcp",
    "unit-converter-mcp",
    "okx-mcp",
    "wikipedia-mcp",
    "bibliomantic-mcp-server",
    "car-price-mcp-main",
    "game-trends-mcp",
    "huggingface-mcp-server",
    "metmuseum-mcp",
    "mcp-server-nationalparks",
    "openapi-mcp-server",
    "weather_mcp",
    "mcp-osint-server",
    "context7",
    "steam-mcp",
    "biomcp",
    "dexpaprika-mcp",
    "mcp-google-map",
    "nasa-mcp",
    "mcp-nixos",
    "paper-search-mcp",
    "scientific_computation_mcp",
    "medcalc",
    "arxiv-mcp-server",
)

LAMBDA_COMMAND_OVERRIDES: dict[str, str] = {
    "biomcp": "node servers/biomcp/stdio-adapter.mjs",
    "bibliomantic-mcp-server": "node servers/bibliomantic-mcp-server/stdio-adapter.mjs",
    "call-for-papers-mcp": "node servers/call-for-papers-mcp/stdio-adapter.mjs",
    "car-price-mcp-main": "node servers/car-price-mcp-main/stdio-adapter.mjs",
    "context7": "node servers/context7/dist/index.js",
    "fruityvice-mcp": "node servers/fruityvice-mcp/stdio-adapter.mjs",
    "game-trends-mcp": "node servers/game-trends-mcp/stdio-adapter.mjs",
    "huggingface-mcp-server": "node servers/huggingface-mcp-server/stdio-adapter.mjs",
    "medcalc": "node servers/medcalc/stdio-adapter.mjs",
    "mcp-hn": "node servers/mcp-hn/stdio-adapter.mjs",
    "mcp-nixos": "node servers/mcp-nixos/stdio-adapter.mjs",
    "mcp-osint-server": "node servers/mcp-osint-server/stdio-adapter.mjs",
    "movie-recommender-mcp": "node servers/movie-recommender-mcp/stdio-adapter.mjs",
    "nasa-mcp": "node servers/nasa-mcp/stdio-adapter.mjs",
    "openapi-mcp-server": "node servers/openapi-mcp-server/stdio-adapter.mjs",
    "paper-search-mcp": "node servers/paper-search-mcp/stdio-adapter.mjs",
    "scientific_computation_mcp": "node servers/scientific_computation_mcp/stdio-adapter.mjs",
    "arxiv-mcp-server": "node servers/arxiv-mcp-server/stdio-adapter.mjs",
    "steam-mcp": "node servers/steam-mcp/build/index.js",
    "time-mcp": "node servers/time-mcp/stdio-adapter.mjs",
    "unit-converter-mcp": "node servers/unit-converter-mcp/stdio-adapter.mjs",
    "weather_mcp": "node servers/weather_mcp/stdio-adapter.mjs",
    "wikipedia-mcp": "node servers/wikipedia-mcp/stdio-adapter.mjs",
}

LAMBDA_TIER_OVERRIDES: dict[str, str] = {
    "biomcp": "heavy",
    "bibliomantic-mcp-server": "medium",
    "car-price-mcp-main": "medium",
    "context7": "medium",
    "dexpaprika-mcp": "heavy",
    "math-mcp": "light",
    "mcp-google-map": "heavy",
    "mcp-hn": "light",
    "metmuseum-mcp": "medium",
    "openapi-mcp-server": "medium",
    "mcp-osint-server": "medium",
    "steam-mcp": "medium",
    "unit-converter-mcp": "light",
    "weather_mcp": "medium",
    "wikipedia-mcp": "light",
    "arxiv-mcp-server": "heavy",
}


@dataclass(frozen=True)
class RegistryServer:
    id: int
    slug: str
    display_name: str
    repo_url: str
    repo_dir: str
    runtime: str
    deploy_target: str
    required_env: tuple[str, ...]
    tool_count: int
    category: str
    domain: str
    start_commands: tuple[str, ...]


def load_registry(path: Path) -> list[RegistryServer]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    servers_raw = raw.get("servers", [])
    if not isinstance(servers_raw, list):
        raise ValueError("Registry 'servers' must be a list")

    parsed: list[RegistryServer] = []
    for item in servers_raw:
        if not isinstance(item, dict):
            raise ValueError("Registry server entries must be objects")
        parsed.append(
            RegistryServer(
                id=int(item["id"]),
                slug=str(item["slug"]),
                display_name=str(item["display_name"]),
                repo_url=str(item["repo_url"]),
                repo_dir=str(item["repo_dir"]),
                runtime=str(item["runtime"]),
                deploy_target=str(item["deploy_target"]),
                required_env=tuple(str(v) for v in item.get("required_env", [])),
                tool_count=int(item["tool_count"]),
                category=str(item["category"]),
                domain=str(item["domain"]),
                start_commands=tuple(str(v) for v in item.get("start_commands", [])),
            )
        )
    return parsed


def select_servers(servers: list[RegistryServer], profile: str) -> list[RegistryServer]:
    by_slug = {server.slug: server for server in servers}
    if profile == "all":
        return sorted(servers, key=lambda s: s.slug)
    if profile == "poc":
        missing = [slug for slug in POC_SLUGS if slug not in by_slug]
        if missing:
            raise ValueError(f"POC slugs missing from registry: {', '.join(missing)}")
        return [by_slug[slug] for slug in POC_SLUGS]
    raise ValueError(f"Unsupported profile: {profile}")


def emit_repos(servers: list[RegistryServer]) -> str:
    lines = [f"{server.slug}\t{server.repo_url}" for server in servers]
    return "\n".join(lines)


def suggested_tier(server: RegistryServer) -> str:
    if server.tool_count <= 5:
        return "light"
    if server.tool_count <= 14:
        return "medium"
    return "heavy"


def parse_template_assignments(template_path: Path) -> dict[str, list[str]]:
    if not template_path.exists():
        return {}

    content = template_path.read_text(encoding="utf-8")
    assignments: dict[str, list[str]] = {}
    function_name: str | None = None
    # Capture per-function block and MCP_SERVERS line.
    function_pattern = re.compile(r"^  ([A-Za-z0-9]+Function):\s*$")
    mcp_pattern = re.compile(r'^\s*MCP_SERVERS:\s*"([^"]*)"\s*$')

    for raw_line in content.splitlines():
        function_match = function_pattern.match(raw_line)
        if function_match:
            function_name = function_match.group(1)
            continue

        mcp_match = mcp_pattern.match(raw_line)
        if mcp_match and function_name:
            names: list[str] = []
            for spec in mcp_match.group(1).split(","):
                part = spec.strip()
                if not part:
                    continue
                server_name = part.split(":", 1)[0].strip()
                if server_name:
                    names.append(server_name)
            assignments[function_name] = names
            function_name = None

    return assignments


def load_template_tier_assignments(template_path: Path) -> dict[str, str]:
    assignments = parse_template_assignments(template_path)
    slug_to_tier: dict[str, str] = {}
    function_to_tier = {
        "LightFunction": "light",
        "MediumFunction": "medium",
        "HeavyFunction": "heavy",
    }
    for function_name, tier_name in function_to_tier.items():
        for slug in assignments.get(function_name, []):
            slug_to_tier[slug] = tier_name
    return slug_to_tier


def build_manifest(
    servers: list[RegistryServer],
    template_path: Path,
    profile: str,
) -> dict[str, Any]:
    selected = select_servers(servers, profile=profile)
    by_target: dict[str, list[dict[str, Any]]] = defaultdict(list)
    runtime_counts = Counter(server.runtime for server in selected)

    for server in selected:
        by_target[server.deploy_target].append(
            {
                "id": server.id,
                "slug": server.slug,
                "display_name": server.display_name,
                "repo_dir": server.repo_dir,
                "tool_count": server.tool_count,
                "category": server.category,
                "domain": server.domain,
                "runtime": server.runtime,
                "required_env": list(server.required_env),
                "start_commands": list(server.start_commands),
                "suggested_tier": suggested_tier(server),
            }
        )

    for key in list(by_target.keys()):
        by_target[key] = sorted(by_target[key], key=lambda item: item["slug"])

    template_assignments = parse_template_assignments(template_path)
    assigned_slugs = sorted({name for names in template_assignments.values() for name in names})
    selected_slugs = {server.slug for server in selected}
    unassigned_registry = sorted(slug for slug in selected_slugs if slug not in assigned_slugs)
    unknown_template = sorted(slug for slug in assigned_slugs if slug not in selected_slugs)

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "profile": profile,
        "registry_total_servers": len(servers),
        "selected_total_servers": len(selected),
        "runtime_counts": dict(sorted(runtime_counts.items(), key=lambda kv: kv[0])),
        "deploy_targets": dict(sorted(by_target.items(), key=lambda kv: kv[0])),
        "template_assignments": template_assignments,
        "mismatch_summary": {
            "assigned_in_template": assigned_slugs,
            "unassigned_registry_servers": unassigned_registry,
            "unknown_template_servers": unknown_template,
        },
    }


def cmd_repos(args: argparse.Namespace) -> int:
    registry = load_registry(args.registry)
    selected = select_servers(registry, profile=args.profile)
    print(emit_repos(selected))
    return 0


def cmd_manifest(args: argparse.Namespace) -> int:
    registry = load_registry(args.registry)
    manifest = build_manifest(registry, template_path=args.template, profile=args.profile)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"Wrote deployment manifest: {args.output}")
    print(f"Selected servers: {manifest['selected_total_servers']}")
    return 0


def _collect_lambda_entries_from_manifest(
    manifest: dict[str, Any],
    include_zip: bool,
    include_image: bool,
) -> list[tuple[str, dict[str, Any]]]:
    deploy_targets = manifest.get("deploy_targets", {})
    if not isinstance(deploy_targets, dict):
        return []

    entries: list[tuple[str, dict[str, Any]]] = []
    if include_zip:
        for item in deploy_targets.get("lambda_zip", []):
            if isinstance(item, dict):
                entries.append(("lambda_zip", item))
    if include_image:
        for item in deploy_targets.get("lambda_image", []):
            if isinstance(item, dict):
                entries.append(("lambda_image", item))
    return entries


def _tier_from_entry(entry: dict[str, Any]) -> str:
    slug = str(entry.get("slug", "")).strip()
    if slug in LAMBDA_TIER_OVERRIDES:
        return LAMBDA_TIER_OVERRIDES[slug]

    tier = str(entry.get("suggested_tier", "medium")).strip().lower()
    if tier in {"light", "medium", "heavy"}:
        return tier
    return "medium"


def _command_from_entry(entry: dict[str, Any]) -> str | None:
    slug = str(entry.get("slug", "")).strip()
    if slug in LAMBDA_COMMAND_OVERRIDES:
        return LAMBDA_COMMAND_OVERRIDES[slug]

    start_commands = entry.get("start_commands", [])
    if not isinstance(start_commands, list):
        return None
    for value in start_commands:
        command = str(value).strip()
        if command:
            return command
    return None


def command_for_server(server: RegistryServer) -> str | None:
    if server.slug in LAMBDA_COMMAND_OVERRIDES:
        return LAMBDA_COMMAND_OVERRIDES[server.slug]
    for command in server.start_commands:
        normalized = str(command).strip()
        if normalized:
            return normalized
    return None


def build_ec2_route_configs(
    servers: list[RegistryServer],
    profile: str,
    layout: str,
    template_path: Path | None = None,
) -> dict[str, list[dict[str, str]]]:
    selected = select_servers(servers, profile=profile)
    routes: dict[str, list[dict[str, str]]] = {}
    template_tiers = load_template_tier_assignments(template_path) if template_path is not None else {}

    if layout in {"shared", "both"}:
        routes["shared"] = []
    if layout in {"tiered", "both"}:
        routes["light"] = []
        routes["medium"] = []
        routes["heavy"] = []

    for server in selected:
        command = command_for_server(server)
        if not command:
            continue
        payload = {"name": server.slug, "command": command}
        if layout in {"shared", "both"}:
            routes["shared"].append(payload)
        if layout in {"tiered", "both"}:
            route_tier = template_tiers.get(server.slug)
            if route_tier is None:
                route_tier = LAMBDA_TIER_OVERRIDES.get(server.slug, suggested_tier(server))
            routes[route_tier].append(payload)

    for route_name in list(routes.keys()):
        routes[route_name] = sorted(routes[route_name], key=lambda item: item["name"])

    return routes


def build_ec2_template(
    servers: list[RegistryServer],
    profile: str,
    layout: str,
    template_path: Path | None = None,
) -> str:
    route_configs = build_ec2_route_configs(servers, profile=profile, layout=layout, template_path=template_path)
    deployment_mode = f"ec2_{layout}"
    lines = [
        'AWSTemplateFormatVersion: "2010-09-09"',
        "Transform: AWS::Serverless-2016-10-31",
        f"Description: Synthetic deployment config for EC2 {layout} MCP evaluation",
        "",
        "Globals:",
        "  Function:",
        "    Timeout: 900",
        "",
        "Resources:",
    ]

    for route_name, route_servers in route_configs.items():
        logical_name = "Ec2SharedFunction" if route_name == "shared" else f"Ec2{route_name.capitalize()}Function"
        route_path = "/mcp" if route_name == "shared" else f"/{route_name}/mcp"
        health_path = "/health" if route_name == "shared" else f"/{route_name}/health"
        server_env = ",".join(f'{item["name"]}:{item["command"]}' for item in route_servers)
        source_tier = "ec2" if route_name == "shared" else route_name
        lines.extend(
            [
                f"  {logical_name}:",
                "    Type: AWS::Serverless::Function",
                "    Properties:",
                f'      FunctionName: "ec2-{route_name}-mcp"',
                "      MemorySize: 1024",
                "      Timeout: 900",
                "      Environment:",
                "        Variables:",
                f'          DEPLOYMENT_MODE: "{deployment_mode}"',
                f'          TIER: "{source_tier}"',
                f'          MCP_SERVERS: "{server_env}"',
                "      Events:",
                "        Mcp:",
                "          Type: HttpApi",
                "          Properties:",
                f"            Path: {route_path}",
                "            Method: POST",
                "        Health:",
                "          Type: HttpApi",
                "          Properties:",
                f"            Path: {health_path}",
                "            Method: GET",
            ]
        )

    return "\n".join(lines) + "\n"


def cmd_lambda_env(args: argparse.Namespace) -> int:
    manifest_raw = json.loads(args.manifest.read_text(encoding="utf-8"))
    if not isinstance(manifest_raw, dict):
        raise ValueError("Manifest root must be an object")

    include_zip = args.include in {"both", "zip"}
    include_image = args.include in {"both", "image"}
    node_only = bool(args.node_only)

    tiers: dict[str, list[dict[str, str]]] = {"light": [], "medium": [], "heavy": []}
    warnings: list[str] = []

    for target, entry in _collect_lambda_entries_from_manifest(
        manifest_raw, include_zip=include_zip, include_image=include_image
    ):
        slug = str(entry.get("slug", "")).strip()
        runtime = str(entry.get("runtime", "")).strip().lower()
        command = _command_from_entry(entry)
        tier = _tier_from_entry(entry)

        if not slug:
            warnings.append(f"Skipped entry with missing slug in {target}")
            continue
        if not command:
            warnings.append(f"Skipped {slug}: no start command")
            continue
        if node_only and runtime != "node":
            warnings.append(f"Skipped {slug}: runtime={runtime or 'unknown'} (node-only mode)")
            continue
        if "," in command:
            warnings.append(f"Skipped {slug}: command contains comma and cannot be encoded safely")
            continue

        tiers[tier].append(
            {
                "slug": slug,
                "command": command,
                "runtime": runtime,
                "deploy_target": target,
            }
        )

    for tier_name in tiers:
        tiers[tier_name] = sorted(tiers[tier_name], key=lambda item: item["slug"])

    env_strings = {
        tier_name: ",".join(f"{item['slug']}:{item['command']}" for item in tiers[tier_name])
        for tier_name in ("light", "medium", "heavy")
    }

    output = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "manifest_path": str(args.manifest),
        "profile": manifest_raw.get("profile", "unknown"),
        "include": args.include,
        "node_only": node_only,
        "env_strings": env_strings,
        "entries_by_tier": tiers,
        "warnings": warnings,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(output, indent=2), encoding="utf-8")

    print(f"Wrote Lambda MCP env mapping: {args.output}")
    print(f'LIGHT_MCP_SERVERS="{env_strings["light"]}"')
    print(f'MEDIUM_MCP_SERVERS="{env_strings["medium"]}"')
    print(f'HEAVY_MCP_SERVERS="{env_strings["heavy"]}"')
    if warnings:
        print(f"Warnings: {len(warnings)} (see output JSON)")
    return 0


def cmd_apply_template_env(args: argparse.Namespace) -> int:
    env_map_raw = json.loads(args.env_json.read_text(encoding="utf-8"))
    if not isinstance(env_map_raw, dict):
        raise ValueError("Lambda env JSON root must be an object")

    env_strings = env_map_raw.get("env_strings", {})
    if not isinstance(env_strings, dict):
        raise ValueError("Lambda env JSON missing env_strings object")

    tier_to_function = {
        "light": "LightFunction",
        "medium": "MediumFunction",
        "heavy": "HeavyFunction",
    }
    desired_by_function: dict[str, str] = {}
    for tier, function_name in tier_to_function.items():
        desired_by_function[function_name] = str(env_strings.get(tier, ""))

    content = args.template.read_text(encoding="utf-8")
    lines = content.splitlines(keepends=True)
    function_pattern = re.compile(r"^  ([A-Za-z0-9]+Function):\s*$")
    mcp_pattern = re.compile(r'^(\s*)MCP_SERVERS:\s*"[^"]*"\s*$')

    current_function: str | None = None
    replaced: dict[str, bool] = {name: False for name in desired_by_function}

    for idx, line in enumerate(lines):
        function_match = function_pattern.match(line.rstrip("\r\n"))
        if function_match:
            current_function = function_match.group(1)
            continue

        mcp_match = mcp_pattern.match(line.rstrip("\r\n"))
        if mcp_match and current_function in desired_by_function:
            indent = mcp_match.group(1)
            new_value = desired_by_function[current_function]
            newline = "\r\n" if line.endswith("\r\n") else "\n"
            lines[idx] = f'{indent}MCP_SERVERS: "{new_value}"{newline}'
            replaced[current_function] = True
            current_function = None

    missing = [name for name, was_replaced in replaced.items() if not was_replaced]
    if missing:
        raise ValueError(f"Failed to locate MCP_SERVERS entries for: {', '.join(missing)}")

    args.template.write_text("".join(lines), encoding="utf-8")
    print(f"Updated template MCP_SERVERS values in: {args.template}")
    for function_name in ("LightFunction", "MediumFunction", "HeavyFunction"):
        print(f"{function_name}: {desired_by_function[function_name]}")
    return 0


def cmd_ec2_config(args: argparse.Namespace) -> int:
    registry = load_registry(args.registry)
    route_configs = build_ec2_route_configs(
        registry,
        profile=args.profile,
        layout=args.layout,
        template_path=args.template,
    )
    payload = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "profile": args.profile,
        "layout": args.layout,
        "route_configs": route_configs,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(f"Wrote EC2 route config: {args.output}")
    for route_name, route_servers in route_configs.items():
        print(f"  {route_name}: {len(route_servers)} servers")

    if args.template_output is not None:
        template_text = build_ec2_template(
            registry,
            profile=args.profile,
            layout=args.layout,
            template_path=args.template,
        )
        args.template_output.parent.mkdir(parents=True, exist_ok=True)
        args.template_output.write_text(template_text, encoding="utf-8")
        print(f"Wrote synthetic EC2 template: {args.template_output}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Registry utilities for MCP server orchestration.")
    sub = parser.add_subparsers(dest="command", required=True)

    repos = sub.add_parser("repos", help="Emit <slug><tab><repo_url> lines for a profile.")
    repos.add_argument("--registry", type=Path, default=Path(__file__).with_name("registry.yaml"))
    repos.add_argument("--profile", choices=("poc", "all"), default="all")
    repos.set_defaults(func=cmd_repos)

    manifest = sub.add_parser(
        "manifest",
        help="Generate a deployment manifest grouped by deploy_target and compared to SAM template.",
    )
    manifest.add_argument("--registry", type=Path, default=Path(__file__).with_name("registry.yaml"))
    manifest.add_argument("--profile", choices=("poc", "all"), default="all")
    manifest.add_argument(
        "--template",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "sam" / "poc" / "template.yaml",
    )
    manifest.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "results" / "deployment_manifest_all.json",
    )
    manifest.set_defaults(func=cmd_manifest)

    lambda_env = sub.add_parser(
        "lambda-env",
        help="Generate Light/Medium/Heavy MCP_SERVERS env strings from a deployment manifest.",
    )
    lambda_env.add_argument(
        "--manifest",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "results" / "deployment_manifest_poc.json",
    )
    lambda_env.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "results" / "lambda_env_from_manifest.json",
    )
    lambda_env.add_argument(
        "--include",
        choices=("both", "zip", "image"),
        default="both",
        help="Which Lambda deploy targets to include from manifest.",
    )
    lambda_env.add_argument(
        "--node-only",
        action="store_true",
        help="Only include servers with runtime=node (recommended for current nodejs20 Lambda wrapper).",
    )
    lambda_env.set_defaults(func=cmd_lambda_env)

    apply_env = sub.add_parser(
        "apply-template-env",
        help="Apply generated Light/Medium/Heavy MCP_SERVERS values into sam/poc/template.yaml.",
    )
    apply_env.add_argument(
        "--env-json",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "results" / "lambda_env_from_manifest_poc.json",
    )
    apply_env.add_argument(
        "--template",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "sam" / "poc" / "template.yaml",
    )
    apply_env.set_defaults(func=cmd_apply_template_env)

    ec2_config = sub.add_parser(
        "ec2-config",
        help="Generate shared and/or tiered EC2 MCP route configs from the registry.",
    )
    ec2_config.add_argument("--registry", type=Path, default=Path(__file__).with_name("registry.yaml"))
    ec2_config.add_argument("--profile", choices=("poc", "all"), default="all")
    ec2_config.add_argument("--layout", choices=("shared", "tiered", "both"), default="both")
    ec2_config.add_argument(
        "--template",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "sam" / "poc" / "template.yaml",
        help="Template used to mirror Light/Medium/Heavy assignments when generating tiered routes.",
    )
    ec2_config.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "results" / "ec2_route_config_all.json",
    )
    ec2_config.add_argument(
        "--template-output",
        type=Path,
        default=None,
        help="Optional synthetic deployment template for harness evaluation.",
    )
    ec2_config.set_defaults(func=cmd_ec2_config)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())

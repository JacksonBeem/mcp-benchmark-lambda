from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from servers.registry_tools import LAMBDA_COMMAND_OVERRIDES, load_registry


DEFAULT_PROFILE = REPO_ROOT / "sam" / "profiles" / "per_server.json"
DEFAULT_REGISTRY = REPO_ROOT / "servers" / "registry.yaml"


@dataclass(frozen=True)
class PerServerFunctionSpec:
    slug: str
    source_tier: str
    route_prefix: str
    function_name: str


def _pascalize(value: str) -> str:
    parts = re.split(r"[^A-Za-z0-9]+", value)
    return "".join(part[:1].upper() + part[1:] for part in parts if part)


def _parameter_name_for_env(env_name: str) -> str:
    parts = env_name.lower().split("_")
    return "".join(part.capitalize() for part in parts if part) + "Param"


def _yaml_quote(value: str) -> str:
    escaped = value.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _resolve_command(slug: str, start_commands: tuple[str, ...]) -> str:
    override = LAMBDA_COMMAND_OVERRIDES.get(slug)
    if override:
        return override
    for command in start_commands:
        normalized = command.strip()
        if normalized.startswith("node "):
            return normalized
    for command in start_commands:
        normalized = command.strip()
        if normalized:
            return normalized
    raise ValueError(f"No start command available for {slug}")


def _load_profile(path: Path) -> tuple[dict, list[PerServerFunctionSpec]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("Per-server profile root must be an object")
    functions_raw = raw.get("functions")
    if not isinstance(functions_raw, list):
        raise ValueError("Per-server profile missing functions array")

    functions: list[PerServerFunctionSpec] = []
    for item in functions_raw:
        if not isinstance(item, dict):
            raise ValueError("Per-server function entries must be objects")
        functions.append(
            PerServerFunctionSpec(
                slug=str(item["slug"]).strip(),
                source_tier=str(item["source_tier"]).strip(),
                route_prefix=str(item["route_prefix"]).strip(),
                function_name=str(item["function_name"]).strip(),
            )
        )
    return raw, functions


def _render_template(profile_path: Path, registry_path: Path) -> str:
    profile_raw, functions = _load_profile(profile_path)
    defaults = profile_raw.get("defaults", {})
    memory_defaults = defaults.get("memory_mb_by_source_tier", {})
    default_timeout = int(defaults.get("timeout_s", 900))

    registry = load_registry(registry_path)
    by_slug = {server.slug: server for server in registry}

    seen_slugs: set[str] = set()
    seen_routes: set[str] = set()
    seen_names: set[str] = set()
    used_envs: set[str] = set()
    rendered_functions: list[str] = []

    for spec in functions:
        if spec.slug in seen_slugs:
            raise ValueError(f"Duplicate slug in profile: {spec.slug}")
        if spec.route_prefix in seen_routes:
            raise ValueError(f"Duplicate route_prefix in profile: {spec.route_prefix}")
        if spec.function_name in seen_names:
            raise ValueError(f"Duplicate function_name in profile: {spec.function_name}")
        seen_slugs.add(spec.slug)
        seen_routes.add(spec.route_prefix)
        seen_names.add(spec.function_name)

        if spec.slug not in by_slug:
            raise ValueError(f"Unknown slug in profile: {spec.slug}")

        server = by_slug[spec.slug]
        memory = memory_defaults.get(spec.source_tier)
        if not isinstance(memory, int):
            raise ValueError(f"Missing memory default for source_tier={spec.source_tier}")

        command = _resolve_command(spec.slug, server.start_commands)
        logical_id = f"{_pascalize(spec.slug)}Function"
        route = spec.route_prefix

        env_lines = [
            "      Environment:",
            "        Variables:",
            f"          DEPLOYMENT_MODE: {_yaml_quote('per_server')}",
            f"          TIER: {_yaml_quote(spec.source_tier)}",
            f"          SERVER_SLUG: {_yaml_quote(spec.slug)}",
            f"          COLD_START_NONCE: !Ref ColdStartNonce",
            f"          MCP_SERVERS: {_yaml_quote(f'{spec.slug}:{command}')}",
        ]
        for env_name in server.required_env:
            used_envs.add(env_name)
            env_lines.append(f"          {env_name}: !Ref {_parameter_name_for_env(env_name)}")

        block = [
            f"  {logical_id}:",
            "    Type: AWS::Serverless::Function",
            "    Properties:",
            f"      FunctionName: {_yaml_quote(spec.function_name)}",
            f"      MemorySize: {memory}",
            f"      CodeUri: {_yaml_quote(f'runtime/{spec.slug}')}",
            *env_lines,
            "      Events:",
            "        McpTransport:",
            "          Type: HttpApi",
            "          Properties:",
            "            ApiId: !Ref McpApi",
            f"            Path: {_yaml_quote(f'/{route}/mcp')}",
            "            Method: POST",
            "        McpTransportHead:",
            "          Type: HttpApi",
            "          Properties:",
            "            ApiId: !Ref McpApi",
            f"            Path: {_yaml_quote(f'/{route}/mcp')}",
            "            Method: HEAD",
            "        Health:",
            "          Type: HttpApi",
            "          Properties:",
            "            ApiId: !Ref McpApi",
            f"            Path: {_yaml_quote(f'/{route}/health')}",
            "            Method: GET",
        ]
        rendered_functions.append("\n".join(block))

    parameter_lines = [
        "Parameters:",
        "  ColdStartNonce:",
        "    Type: String",
        '    Default: "initial"',
        "    Description: Change this value to force cold starts on all Lambdas",
    ]
    for env_name in sorted(used_envs):
        parameter_name = _parameter_name_for_env(env_name)
        parameter_lines.extend(
            [
                f"  {parameter_name}:",
                "    Type: String",
                '    Default: ""',
                "    NoEcho: true",
                f"    Description: Optional value for {env_name}",
            ]
        )

    lines = [
        'AWSTemplateFormatVersion: "2010-09-09"',
        "Transform: AWS::Serverless-2016-10-31",
        "Description: MCP Benchmark - one Lambda per deployed server",
        "",
        "Globals:",
        "  Function:",
        "    Runtime: nodejs20.x",
        "    Architectures: [x86_64]",
        f"    Timeout: {default_timeout}",
        "    Handler: wrapper/dist/lambda-handler.handler",
        "",
        *parameter_lines,
        "",
        "Resources:",
        "  McpApi:",
        "    Type: AWS::Serverless::HttpApi",
        "    Properties:",
        "      StageName: prod",
        "",
        "\n\n".join(rendered_functions),
        "",
        "Outputs:",
        "  ApiEndpoint:",
        '    Value: !Sub "https://${McpApi}.execute-api.${AWS::Region}.amazonaws.com/prod"',
        "  FunctionCount:",
        f'    Value: "{len(rendered_functions)}"',
    ]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate the per-server SAM template from the profile.")
    parser.add_argument("--profile", type=Path, default=DEFAULT_PROFILE)
    parser.add_argument("--registry", type=Path, default=DEFAULT_REGISTRY)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    profile_path = args.profile.resolve()
    output_path = args.output.resolve() if args.output else profile_path.parent.parent / "per_server" / "template.generated.yaml"
    registry_path = args.registry.resolve()

    content = _render_template(profile_path=profile_path, registry_path=registry_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(content, encoding="utf-8")

    _, functions = _load_profile(profile_path)
    print(f"Wrote per-server SAM template: {output_path}")
    print(f"Functions: {len(functions)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path
import re


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "results" / "deployed_compatibility_matrix.json"
TEMPLATE = ROOT / "sam" / "poc" / "template.yaml"
REGISTRY = ROOT / "servers" / "registry.yaml"
OUTPUT_DIR = ROOT / "sam" / "poc" / "manifests"
TOOL_NAME_SEPARATOR = "__"
TIERS = ("light", "medium", "heavy")


def read_template_assignments() -> dict[str, str]:
    text = TEMPLATE.read_text(encoding="utf-8")
    assignments: dict[str, str] = {}
    function_to_tier = {
        "LightFunction": "light",
        "MediumFunction": "medium",
        "HeavyFunction": "heavy",
    }

    current_function: str | None = None
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if match := re.match(r"^  ([A-Za-z0-9]+Function):\s*$", line):
            current_function = match.group(1)
            continue
        if match := re.match(r'^\s*MCP_SERVERS:\s*"([^"]*)"\s*$', line):
            if current_function not in function_to_tier:
                continue
            tier = function_to_tier[current_function]
            for spec in [part.strip() for part in match.group(1).split(",") if part.strip()]:
                slug = spec.split(":", 1)[0].strip()
                if slug:
                    assignments[slug] = tier
            current_function = None

    return assignments


def read_registry_expected_tools() -> dict[str, list[str]]:
    raw = json.loads(REGISTRY.read_text(encoding="utf-8"))
    servers = raw.get("servers", [])
    if not isinstance(servers, list):
        raise ValueError("registry servers must be a list")

    expected_by_slug: dict[str, list[str]] = {}
    for item in servers:
        if not isinstance(item, dict):
            continue
        slug = item.get("slug")
        expected_tools = item.get("expected_tools")
        if not isinstance(slug, str) or not isinstance(expected_tools, list):
            continue
        names = [tool for tool in expected_tools if isinstance(tool, str) and tool]
        if names:
            expected_by_slug[slug] = names
    return expected_by_slug


def main() -> int:
    raw = json.loads(SOURCE.read_text(encoding="utf-8"))
    results = raw.get("results", [])
    if not isinstance(results, list):
        raise ValueError("results must be a list")

    assignments = read_template_assignments()
    registry_expected_tools = read_registry_expected_tools()
    by_tier: dict[str, list[dict[str, object]]] = {tier: [] for tier in TIERS}
    for item in results:
        if not isinstance(item, dict):
            continue
        listed = item.get("listed")
        listed_tools = item.get("listed_tools")
        slug = item.get("slug")
        tier = assignments.get(str(slug))
        if tier not in TIERS or listed is not True or not isinstance(listed_tools, list) or not isinstance(slug, str):
            continue
        by_tier[tier].append(item)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    for tier in TIERS:
        tools: list[dict[str, object]] = []
        tools_by_server: dict[str, list[str]] = defaultdict(list)

        for item in sorted(by_tier[tier], key=lambda entry: str(entry["slug"])):
            slug = str(item["slug"])
            for full_name in item["listed_tools"]:
                if not isinstance(full_name, str):
                    continue
                if TOOL_NAME_SEPARATOR not in full_name:
                    continue
                server_name, bare_tool_name = full_name.split(TOOL_NAME_SEPARATOR, 1)
                if server_name != slug or not bare_tool_name:
                    continue
                tools_by_server[slug].append(bare_tool_name)
                tools.append(
                    {
                        "name": full_name,
                        "description": f"Tool {bare_tool_name} from {slug}",
                        "inputSchema": {
                            "type": "object",
                            "additionalProperties": True,
                        },
                        "annotations": {
                            "legacy_name": f"{slug}/{bare_tool_name}",
                        },
                    }
                )

        for slug, assigned_tier in sorted(assignments.items()):
            if assigned_tier != tier or slug in tools_by_server:
                continue
            for bare_tool_name in registry_expected_tools.get(slug, []):
                tools_by_server[slug].append(bare_tool_name)
                tools.append(
                    {
                        "name": f"{slug}{TOOL_NAME_SEPARATOR}{bare_tool_name}",
                        "description": f"Tool {bare_tool_name} from {slug}",
                        "inputSchema": {
                            "type": "object",
                            "additionalProperties": True,
                        },
                        "annotations": {
                            "legacy_name": f"{slug}/{bare_tool_name}",
                        },
                    }
                )

        payload = {
            "generatedAt": raw.get("generated_at"),
            "source": str(SOURCE.relative_to(ROOT)).replace("\\", "/"),
            "template": str(TEMPLATE.relative_to(ROOT)).replace("\\", "/"),
            "tier": tier,
            "serverCount": len(tools_by_server),
            "toolCount": len(tools),
            "tools": tools,
            "toolsByServer": dict(sorted(tools_by_server.items(), key=lambda item: item[0])),
        }

        output_path = OUTPUT_DIR / f"{tier}.tool-manifest.json"
        output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {output_path} ({payload['serverCount']} servers, {payload['toolCount']} tools)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

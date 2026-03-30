from __future__ import annotations

import json
from collections import defaultdict
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "results" / "deployed_compatibility_matrix.json"
OUTPUT_DIR = ROOT / "sam" / "poc" / "manifests"
TOOL_NAME_SEPARATOR = "__"
TIERS = ("light", "medium", "heavy")


def main() -> int:
    raw = json.loads(SOURCE.read_text(encoding="utf-8"))
    results = raw.get("results", [])
    if not isinstance(results, list):
        raise ValueError("results must be a list")

    by_tier: dict[str, list[dict[str, object]]] = {tier: [] for tier in TIERS}
    for item in results:
        if not isinstance(item, dict):
            continue
        tier = item.get("tier")
        listed = item.get("listed")
        listed_tools = item.get("listed_tools")
        slug = item.get("slug")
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

        payload = {
            "generatedAt": raw.get("generated_at"),
            "source": str(SOURCE.relative_to(ROOT)).replace("\\", "/"),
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

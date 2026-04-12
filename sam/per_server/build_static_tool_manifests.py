from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
PROFILE = ROOT / "sam" / "profiles" / "per_server.json"
SOURCE_MANIFESTS = {
    "light": ROOT / "sam" / "poc" / "manifests" / "light.tool-manifest.json",
    "medium": ROOT / "sam" / "poc" / "manifests" / "medium.tool-manifest.json",
    "heavy": ROOT / "sam" / "poc" / "manifests" / "heavy.tool-manifest.json",
}
OUTPUT_DIR = ROOT / "sam" / "per_server" / "manifests"


def _load_profile() -> list[dict[str, str]]:
    raw = json.loads(PROFILE.read_text(encoding="utf-8"))
    functions = raw.get("functions", [])
    if not isinstance(functions, list):
        raise ValueError("per_server profile missing functions list")
    result: list[dict[str, str]] = []
    for item in functions:
        if not isinstance(item, dict):
            continue
        slug = item.get("slug")
        source_tier = item.get("source_tier")
        if isinstance(slug, str) and isinstance(source_tier, str):
            result.append({"slug": slug, "source_tier": source_tier})
    return result


def _load_source_manifests() -> dict[str, dict]:
    manifests: dict[str, dict] = {}
    for tier, path in SOURCE_MANIFESTS.items():
        if not path.exists():
            raise FileNotFoundError(f"Missing source tier manifest: {path}")
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict):
            raise ValueError(f"Tier manifest root must be an object: {path}")
        manifests[tier] = payload
    return manifests


def main() -> int:
    functions = _load_profile()
    source_manifests = _load_source_manifests()
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

    for item in functions:
        slug = item["slug"]
        source_tier = item["source_tier"]
        source = source_manifests.get(source_tier)
        if source is None:
            raise ValueError(f"Unknown source_tier={source_tier} for {slug}")

        tools_by_server = source.get("toolsByServer", {})
        if not isinstance(tools_by_server, dict):
            raise ValueError(f"Invalid toolsByServer in source tier manifest for {source_tier}")

        bare_tools = tools_by_server.get(slug)
        if not isinstance(bare_tools, list):
            raise KeyError(f"Slug {slug} not present in {source_tier} tier manifest")

        full_name_prefix = f"{slug}__"
        all_tools = source.get("tools", [])
        if not isinstance(all_tools, list):
            raise ValueError(f"Invalid tools array in source tier manifest for {source_tier}")
        selected_tools = [
            tool
            for tool in all_tools
            if isinstance(tool, dict) and isinstance(tool.get("name"), str) and tool["name"].startswith(full_name_prefix)
        ]

        payload = {
            "generatedAt": source.get("generatedAt"),
            "source": str(SOURCE_MANIFESTS[source_tier].relative_to(ROOT)).replace("\\", "/"),
            "profile": str(PROFILE.relative_to(ROOT)).replace("\\", "/"),
            "server": slug,
            "sourceTier": source_tier,
            "serverCount": 1,
            "toolCount": len(selected_tools),
            "tools": selected_tools,
            "toolsByServer": {slug: list(bare_tools)},
        }
        output_path = OUTPUT_DIR / f"{slug}.tool-manifest.json"
        output_path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"Wrote {output_path} ({payload['toolCount']} tools)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

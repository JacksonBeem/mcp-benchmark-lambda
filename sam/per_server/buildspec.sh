#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
cd "${PROJECT_ROOT}"

PYTHON_BIN="${PYTHON_BIN:-python}"
if ! command -v "${PYTHON_BIN}" >/dev/null 2>&1; then
    if command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN="python3"
    else
        echo "ERROR: Python not found in PATH."
        exit 1
    fi
fi

echo "=== Building wrapper ==="
cd wrapper && npm ci && npm run build && cd ..

echo "=== Generating per-server SAM template ==="
"${PYTHON_BIN}" sam/per_server/generate_template.py

echo "=== Generating per-server static tool manifests ==="
"${PYTHON_BIN}" sam/per_server/build_static_tool_manifests.py

echo "=== Verifying deployable Node MCP servers ==="
require_any() {
    local server="$1"
    shift
    for candidate in "$@"; do
        if [ -e "$candidate" ]; then
            return 0
        fi
    done
    echo "ERROR: servers/$server missing expected runtime artifacts."
    echo "Checked:"
    for candidate in "$@"; do
        echo "  - $candidate"
    done
    echo "Run: bash servers/install-poc.sh"
    exit 1
}

runtime_candidates() {
    local server="$1"
    case "$server" in
        context7)
            printf '%s\n' \
                "servers/${server}/packages/mcp/dist/index.js" \
                "servers/${server}/packages/mcp/package.json"
            ;;
        arxiv-mcp-server|mcp-hn|biomcp|time-mcp|unit-converter-mcp|weather_mcp|fruityvice-mcp|game-trends-mcp|huggingface-mcp-server|mcp-osint-server|movie-recommender-mcp|car-price-mcp-main|call-for-papers-mcp|mcp-nixos|medcalc|nasa-mcp|paper-search-mcp|scientific_computation_mcp|wikipedia-mcp)
            printf '%s\n' "servers/${server}/stdio-adapter.mjs"
            ;;
        openapi-mcp-server)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs" \
                "servers/${server}/package.json"
            ;;
        bibliomantic-mcp-server)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs" \
                "servers/${server}/iching.py"
            ;;
        *)
            printf '%s\n' \
                "servers/${server}/build/index.js" \
                "servers/${server}/dist/index.js"
            ;;
    esac
}

read_per_server_profile() {
    "${PYTHON_BIN}" - <<'PY'
import json
from pathlib import Path

profile = json.loads(Path("sam/profiles/per_server.json").read_text(encoding="utf-8"))
for item in profile.get("functions", []):
    if not isinstance(item, dict):
        continue
    slug = item.get("slug")
    if isinstance(slug, str) and slug.strip():
        print(slug.strip())
PY
}

RUNTIME_ROOT="sam/per_server/runtime"
echo "=== Building per-server runtime payloads at ${RUNTIME_ROOT} ==="
rm -rf "${RUNTIME_ROOT}"
mkdir -p "${RUNTIME_ROOT}"

copy_wrapper_dist() {
    local slug="$1"
    mkdir -p "${RUNTIME_ROOT}/${slug}/wrapper"
    cp -R wrapper/dist "${RUNTIME_ROOT}/${slug}/wrapper/"
    cp wrapper/package.json "${RUNTIME_ROOT}/${slug}/wrapper/package.json"
}

install_prod_deps() {
    local dst="$1"
    if [ ! -f "${dst}/package.json" ]; then
        return 0
    fi

    if [ -f "${dst}/package-lock.json" ] || [ -f "${dst}/npm-shrinkwrap.json" ]; then
        if ! (cd "${dst}" && npm ci --omit=dev --ignore-scripts >/dev/null 2>&1); then
            (cd "${dst}" && npm install --omit=dev --ignore-scripts >/dev/null 2>&1)
        fi
    else
        (cd "${dst}" && npm install --omit=dev --ignore-scripts >/dev/null 2>&1)
    fi
}

copy_node_server_runtime() {
    local slug="$1"
    local src="servers/${slug}"
    local dst="${RUNTIME_ROOT}/${slug}/servers/${slug}"

    mkdir -p "${dst}"

    if [ "${slug}" = "context7" ]; then
        mkdir -p "${dst}/dist"
        cp -R "${src}/packages/mcp/dist/." "${dst}/dist/"
        cp "${src}/packages/mcp/package.json" "${dst}/package.json"
        if [ -f "${src}/packages/mcp/package-lock.json" ]; then
            cp "${src}/packages/mcp/package-lock.json" "${dst}/package-lock.json"
        fi
        install_prod_deps "${dst}"
    elif [ "${slug}" = "openapi-mcp-server" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        cp "${src}/package.json" "${dst}/package.json"
        if [ -f "${src}/package-lock.json" ]; then
            cp "${src}/package-lock.json" "${dst}/package-lock.json"
        fi
        install_prod_deps "${dst}"
    elif [ "${slug}" = "bibliomantic-mcp-server" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        cp "${src}/iching.py" "${dst}/iching.py"
    elif [[ " arxiv-mcp-server mcp-hn biomcp time-mcp unit-converter-mcp weather_mcp fruityvice-mcp game-trends-mcp huggingface-mcp-server mcp-osint-server movie-recommender-mcp car-price-mcp-main call-for-papers-mcp mcp-nixos medcalc nasa-mcp paper-search-mcp scientific_computation_mcp wikipedia-mcp " == *" ${slug} "* ]]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
    else
        if [ -d "${src}/build" ]; then
            mkdir -p "${dst}/build"
            cp -R "${src}/build/." "${dst}/build/"
        fi
        if [ -d "${src}/dist" ]; then
            mkdir -p "${dst}/dist"
            cp -R "${src}/dist/." "${dst}/dist/"
        fi
        for file in package.json package-lock.json npm-shrinkwrap.json; do
            if [ -f "${src}/${file}" ]; then
                cp "${src}/${file}" "${dst}/"
            fi
        done
        install_prod_deps "${dst}"
    fi

    rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
    find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
    find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
}

declare -A STAGED=()
while IFS= read -r slug; do
    if [ -z "${slug}" ]; then
        continue
    fi
    if [ "${STAGED[$slug]+set}" = "set" ]; then
        continue
    fi

    mapfile -t candidates < <(runtime_candidates "$slug")
    require_any "$slug" "${candidates[@]}"
    copy_wrapper_dist "$slug"
    copy_node_server_runtime "$slug"

    manifest_path="sam/per_server/manifests/${slug}.tool-manifest.json"
    if [ ! -f "${manifest_path}" ]; then
        echo "ERROR: Missing static manifest ${manifest_path}"
        exit 1
    fi
    cp "${manifest_path}" "${RUNTIME_ROOT}/${slug}/tool-manifest.json"

    STAGED[$slug]=1
done < <(read_per_server_profile)

echo "=== SAM build ==="
SAM_BIN=""
if command -v sam >/dev/null 2>&1; then
    SAM_BIN="sam"
elif command -v sam.cmd >/dev/null 2>&1; then
    SAM_BIN="sam.cmd"
else
    echo "WARN: SAM CLI not found in this shell."
    echo "Runtime payloads were staged successfully under ${RUNTIME_ROOT}."
    echo "Run this in PowerShell to continue:"
    echo "  sam build --template-file sam/per_server/template.generated.yaml"
    exit 0
fi

"${SAM_BIN}" build --template-file sam/per_server/template.generated.yaml --use-container

echo "=== Done. Deploy with: sam deploy --config-env per_server ==="

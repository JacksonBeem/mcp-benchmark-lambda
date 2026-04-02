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
        arxiv-mcp-server)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        mcp-hn)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        biomcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        openapi-mcp-server)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs" \
                "servers/${server}/package.json"
            ;;
        time-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        unit-converter-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        weather_mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        fruityvice-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        game-trends-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        huggingface-mcp-server)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        mcp-osint-server)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        movie-recommender-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        car-price-mcp-main)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        call-for-papers-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        bibliomantic-mcp-server)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs" \
                "servers/${server}/iching.py"
            ;;
        mcp-nixos)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        medcalc)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        nasa-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        paper-search-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        scientific_computation_mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        wikipedia-mcp)
            printf '%s\n' \
                "servers/${server}/stdio-adapter.mjs"
            ;;
        *)
            printf '%s\n' \
                "servers/${server}/build/index.js" \
                "servers/${server}/dist/index.js"
            ;;
    esac
}

read_template_tier_servers() {
    "$PYTHON_BIN" - <<'PY'
import pathlib
import re

template_path = pathlib.Path("sam/poc/template.yaml")
text = template_path.read_text(encoding="utf-8")
lines = text.splitlines()

function_to_tier = {
    "LightFunction": "light",
    "MediumFunction": "medium",
    "HeavyFunction": "heavy",
}

current_function = None
for line in lines:
    m_fn = re.match(r"^  ([A-Za-z0-9]+Function):\s*$", line)
    if m_fn:
        current_function = m_fn.group(1)
        continue

    m_env = re.match(r'^\s*MCP_SERVERS:\s*"([^"]*)"\s*$', line)
    if m_env and current_function in function_to_tier:
        tier = function_to_tier[current_function]
        specs = [item.strip() for item in m_env.group(1).split(",") if item.strip()]
        for spec in specs:
            name = spec.split(":", 1)[0].strip()
            if name:
                print(f"{tier}\t{name}")
        current_function = None
PY
}

RUNTIME_ROOT="sam/poc/runtime"
echo "=== Building runtime-only Lambda payloads at ${RUNTIME_ROOT} ==="
rm -rf "${RUNTIME_ROOT}"
mkdir -p "${RUNTIME_ROOT}/light" "${RUNTIME_ROOT}/medium" "${RUNTIME_ROOT}/heavy"

copy_wrapper_dist() {
    local tier="$1"
    mkdir -p "${RUNTIME_ROOT}/${tier}/wrapper"
    cp -R wrapper/dist "${RUNTIME_ROOT}/${tier}/wrapper/"
    cp wrapper/package.json "${RUNTIME_ROOT}/${tier}/wrapper/package.json"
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
    local tier="$1"
    local server="$2"
    local src="servers/${server}"
    local dst="${RUNTIME_ROOT}/${tier}/servers/${server}"

    mkdir -p "${dst}"

    if [ "${server}" = "context7" ]; then
        mkdir -p "${dst}/dist"
        cp -R "${src}/packages/mcp/dist/." "${dst}/dist/"
        cp "${src}/packages/mcp/package.json" "${dst}/package.json"
        if [ -f "${src}/packages/mcp/package-lock.json" ]; then
            cp "${src}/packages/mcp/package-lock.json" "${dst}/package-lock.json"
        fi
        install_prod_deps "${dst}"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "arxiv-mcp-server" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "mcp-hn" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "biomcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "openapi-mcp-server" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        cp "${src}/package.json" "${dst}/package.json"
        if [ -f "${src}/package-lock.json" ]; then
            cp "${src}/package-lock.json" "${dst}/package-lock.json"
        fi
        install_prod_deps "${dst}"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "time-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "unit-converter-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "weather_mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "fruityvice-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "game-trends-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "huggingface-mcp-server" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "mcp-osint-server" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "movie-recommender-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "car-price-mcp-main" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "call-for-papers-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "bibliomantic-mcp-server" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        cp "${src}/iching.py" "${dst}/iching.py"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "mcp-nixos" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "medcalc" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "nasa-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "paper-search-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "scientific_computation_mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

    if [ "${server}" = "wikipedia-mcp" ]; then
        cp "${src}/stdio-adapter.mjs" "${dst}/stdio-adapter.mjs"
        rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
        find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
        find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
        return 0
    fi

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

    rm -rf "${dst}/.claude" "${dst}/.agents" "${dst}/wikipedia-mcp-env" "${dst}/node_modules/.bin" 2>/dev/null || true
    # Windows/SAM upload can fail on nested .bin shims/reparse points inside node_modules.
    find "${dst}" -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
    find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
}

# Deployable subset that fits Lambda zip size constraints on Windows/SAM.
# Keep this mapping aligned with MCP_SERVERS in sam/poc/template.yaml.
copy_wrapper_dist "light"
copy_wrapper_dist "medium"
copy_wrapper_dist "heavy"

declare -A STAGED=()
while IFS=$'\t' read -r tier server; do
    if [ -z "${tier}" ] || [ -z "${server}" ]; then
        continue
    fi
    key="${tier}:${server}"
    if [ "${STAGED[$key]+set}" = "set" ]; then
        continue
    fi

    mapfile -t candidates < <(runtime_candidates "$server")
    require_any "$server" "${candidates[@]}"
    copy_node_server_runtime "${tier}" "${server}"
    STAGED[$key]=1
done < <(read_template_tier_servers)

echo "=== Copying static tool manifests ==="
for tier in light medium heavy; do
    manifest_path="sam/poc/manifests/${tier}.tool-manifest.json"
    if [ ! -f "${manifest_path}" ]; then
        echo "ERROR: Missing static manifest ${manifest_path}"
        echo "Run: python sam/poc/build-static-tool-manifests.py"
        exit 1
    fi
    cp "${manifest_path}" "${RUNTIME_ROOT}/${tier}/tool-manifest.json"
done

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
    echo "  sam build --template-file sam/poc/template.yaml"
    exit 0
fi

cd sam/poc && "${SAM_BIN}" build --use-container

echo "=== Done. Deploy with: cd sam/poc && sam deploy --guided ==="

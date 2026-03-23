#!/bin/bash
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
cd "${PROJECT_ROOT}"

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

require_any "math-mcp" "servers/math-mcp/build/index.js" "servers/math-mcp/dist/index.js"
require_any "mcp-server-nationalparks" "servers/mcp-server-nationalparks/build/index.js"
require_any "okx-mcp" "servers/okx-mcp/build/index.js"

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
    find "${dst}" -type d \( -name tests -o -name test -o -name docs -o -name .github \) -prune -exec rm -rf {} + 2>/dev/null || true
}

# Deployable subset that fits Lambda zip size constraints on Windows/SAM.
copy_wrapper_dist "light"
copy_wrapper_dist "medium"
copy_wrapper_dist "heavy"

copy_node_server_runtime "light" "math-mcp"
copy_node_server_runtime "medium" "mcp-server-nationalparks"
copy_node_server_runtime "medium" "okx-mcp"
copy_node_server_runtime "heavy" "math-mcp"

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

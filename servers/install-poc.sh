#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

if [ -z "${PYTHON_BIN:-}" ]; then
  PYTHON_BIN="python"
  if command -v python3 >/dev/null 2>&1; then
    PYTHON_BIN="python3"
  fi
fi
REGISTRY_TOOL="${PWD}/registry_tools.py"

if [ ! -f "${REGISTRY_TOOL}" ]; then
  echo "ERROR: Missing registry helper at ${REGISTRY_TOOL}"
  exit 1
fi

try_python_setup() {
  local name="$1"

  if [ -f "pyproject.toml" ] || [ -f "setup.py" ]; then
    echo "INFO: Installing Python package (editable) for $name"
    if "$PYTHON_BIN" -m pip install -e .; then
      echo "INFO: Installed Python package for $name"
      return 0
    fi
    if "$PYTHON_BIN" -m pip install --break-system-packages -e .; then
      echo "INFO: Installed Python package for $name using --break-system-packages"
      return 0
    fi
    echo "WARN: Python editable install failed for $name; continuing as skipped"
    SKIPPED+=("$name")
    return 0
  fi

  if [ -f "requirements.txt" ] && { [ -f "server.py" ] || [ -f "app.py" ] || [ -f "main.py" ]; }; then
    echo "INFO: Installing Python requirements for $name"
    if "$PYTHON_BIN" -m pip install -r requirements.txt; then
      echo "INFO: Installed requirements for $name"
      return 0
    fi
    if "$PYTHON_BIN" -m pip install --break-system-packages -r requirements.txt; then
      echo "INFO: Installed requirements for $name using --break-system-packages"
      return 0
    fi
    echo "WARN: requirements.txt install failed for $name; continuing as skipped"
    SKIPPED+=("$name")
    return 0
  fi

  return 1
}

has_npm_script() {
  local script_name="$1"
  node -e "const p=require('./package.json'); process.exit(p.scripts && p.scripts['${script_name}'] ? 0 : 1)"
}

has_entrypoint_hint() {
  [ -f "build/index.js" ] || [ -f "dist/index.js" ] || [ -f "index.js" ] || [ -f "App.js" ]
}

cleanup_packaging_artifacts() {
  rm -rf .claude .agents wikipedia-mcp-env || true
  find . -type d -path "*/node_modules/.bin" -prune -exec rm -rf {} + 2>/dev/null || true
}

FAILED=()
SKIPPED=()
echo "INFO: Loading repo list from registry..."
REPO_LIST_FILE="$(mktemp)"
"$PYTHON_BIN" "${REGISTRY_TOOL}" repos --profile poc > "${REPO_LIST_FILE}"
TOTAL_REPOS="$(wc -l < "${REPO_LIST_FILE}" | tr -d '[:space:]')"
echo "INFO: ${TOTAL_REPOS} repos to process"

while IFS=$'\t' read -r name repo; do
  if [ -z "${name}" ] || [ -z "${repo}" ]; then
    continue
  fi
  echo "=== $name ==="
  if [ ! -d "$name" ]; then
    git clone --depth 1 "$repo" "$name"
  fi
  cd "$name"

  # Remove editor/agent metadata that can include reparse points and break SAM packaging on Windows.
  cleanup_packaging_artifacts

  if [ -f "package.json" ]; then
    if [ -f "pnpm-workspace.yaml" ]; then
      echo "INFO: pnpm workspace detected ($name)"
      if ! npx pnpm install; then
        echo "WARN: pnpm install failed for $name"
        FAILED+=("$name")
        cd ..
        continue
      fi

      if [ "$name" = "context7" ]; then
        echo "INFO: building Context7 MCP package via pnpm+tsc ($name)"
        if ! npx pnpm --filter @upstash/context7-mcp exec tsc; then
          echo "WARN: context7 MCP build failed for $name"
          FAILED+=("$name")
          cd ..
          continue
        fi
      elif has_npm_script "build:stdio"; then
        echo "INFO: pnpm run build:stdio ($name)"
        if ! npx pnpm run build:stdio; then
          echo "WARN: pnpm run build:stdio failed for $name"
          FAILED+=("$name")
          cd ..
          continue
        fi
      elif has_npm_script "build"; then
        echo "INFO: pnpm run build ($name)"
        if ! npx pnpm run build; then
          echo "WARN: pnpm run build failed for $name"
          FAILED+=("$name")
          cd ..
          continue
        fi
      elif has_entrypoint_hint; then
        echo "INFO: No workspace build script in $name; using existing source/entrypoint files"
      elif try_python_setup "$name"; then
        :
      else
        echo "WARN: No recognized build script or entrypoint in $name; skipping"
        SKIPPED+=("$name")
      fi
    else
      echo "INFO: npm install ($name)"
      if ! npm install; then
        echo "WARN: npm install failed for $name"
        FAILED+=("$name")
        cd ..
        continue
      fi

      if has_npm_script "build:stdio"; then
        echo "INFO: npm run build:stdio ($name)"
        if ! npm run build:stdio; then
          echo "WARN: npm run build:stdio failed for $name"
          FAILED+=("$name")
          cd ..
          continue
        fi
      elif has_npm_script "build"; then
        echo "INFO: npm run build ($name)"
        if ! npm run build; then
          echo "WARN: npm run build failed for $name"
          FAILED+=("$name")
          cd ..
          continue
        fi
      elif has_entrypoint_hint; then
        echo "INFO: No npm build script in $name; using existing source/entrypoint files"
      elif try_python_setup "$name"; then
        :
      else
        echo "WARN: No recognized build script or entrypoint in $name; skipping"
        SKIPPED+=("$name")
      fi
    fi
  elif try_python_setup "$name"; then
    :
  else
    echo "WARN: No Node or Python build metadata in $name; skipping"
    SKIPPED+=("$name")
  fi

  # Remove non-runtime artifacts after install/build as well.
  cleanup_packaging_artifacts

  cd ..
done < "${REPO_LIST_FILE}"

rm -f "${REPO_LIST_FILE}"

if [ ${#SKIPPED[@]} -gt 0 ]; then
  echo "SKIPPED: ${SKIPPED[*]}"
fi

if [ ${#FAILED[@]} -gt 0 ]; then
  echo "FAILED TO BUILD: ${FAILED[*]}"
  exit 1
fi
echo "=== All PoC servers installed ==="

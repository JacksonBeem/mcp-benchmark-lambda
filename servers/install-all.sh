#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

declare -A REPOS=(
  ["math-mcp"]="https://github.com/EthanHenrickson/math-mcp.git"
  ["fruityvice-mcp"]="https://github.com/CelalKhalilov/fruityvice-mcp.git"
  ["weather_mcp"]="https://github.com/HarunGuclu/weather_mcp.git"
  ["mcp-server-nationalparks"]="https://github.com/KyrieTangSheng/mcp-server-nationalparks.git"
  ["wikipedia-mcp"]="https://github.com/Rudra-ravi/wikipedia-mcp.git"
  ["okx-mcp"]="https://github.com/esshka/okx-mcp.git"
  ["huggingface-mcp-server"]="https://github.com/shreyaskarnik/huggingface-mcp-server.git"
  ["paper-search-mcp"]="https://github.com/openags/paper-search-mcp.git"
  ["nasa-mcp"]="https://github.com/AnCode666/nasa-mcp.git"
  ["biomcp"]="https://github.com/genomoncology/biomcp.git"
  ["car-price-mcp-main"]="https://github.com/yusaaztrk/car-price-mcp-main.git"
  ["game-trends-mcp"]="https://github.com/halismertkir/game-trends-mcp.git"
  ["mcp-nixos"]="https://github.com/utensils/mcp-nixos.git"
  ["dexpaprika-mcp"]="https://github.com/coinpaprika/dexpaprika-mcp.git"
  ["mcp-google-map"]="https://github.com/cablate/mcp-google-map.git"
  ["metmuseum-mcp"]="https://github.com/mikechao/metmuseum-mcp.git"
  ["mcp-reddit"]="https://github.com/dumyCq/mcp-reddit.git"
)

PYTHON_BIN="python"
if command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="python3"
fi

try_python_setup() {
  local name="$1"

  if [ -f "pyproject.toml" ] || [ -f "setup.py" ]; then
    if "$PYTHON_BIN" -m pip install -e . 2>&1 | tail -3; then
      echo "INFO: Installed Python package for $name"
      return 0
    fi
    if "$PYTHON_BIN" -m pip install --break-system-packages -e . 2>&1 | tail -3; then
      echo "INFO: Installed Python package for $name using --break-system-packages"
      return 0
    fi
    echo "WARN: Python editable install failed for $name; continuing as skipped"
    SKIPPED+=("$name")
    return 0
  fi

  if [ -f "requirements.txt" ] && { [ -f "server.py" ] || [ -f "app.py" ] || [ -f "main.py" ]; }; then
    echo "INFO: Source-based Python server detected in $name; no build step required"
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
for name in $(printf "%s\n" "${!REPOS[@]}" | sort); do
  echo "=== $name ==="
  if [ ! -d "$name" ]; then
    git clone --depth 1 "${REPOS[$name]}" "$name"
  fi
  cd "$name"

  # Remove editor/agent metadata that can include reparse points and break SAM packaging on Windows.
  cleanup_packaging_artifacts

  if [ -f "package.json" ]; then
    if ! npm install 2>&1 | tail -3; then
      echo "WARN: npm install failed for $name"
      FAILED+=("$name")
      cd ..
      continue
    fi

    if has_npm_script "build:stdio"; then
      if ! npm run build:stdio 2>&1 | tail -3; then
        echo "WARN: npm run build:stdio failed for $name"
        FAILED+=("$name")
        cd ..
        continue
      fi
    elif has_npm_script "build"; then
      if ! npm run build 2>&1 | tail -3; then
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
  elif try_python_setup "$name"; then
    :
  else
    echo "WARN: No Node or Python build metadata in $name; skipping"
    SKIPPED+=("$name")
  fi

  # Remove non-runtime artifacts after install/build as well.
  cleanup_packaging_artifacts

  cd ..
done

if [ ${#SKIPPED[@]} -gt 0 ]; then
  echo "SKIPPED (non-Node repos): ${SKIPPED[*]}"
fi

if [ ${#FAILED[@]} -gt 0 ]; then
  echo "FAILED TO BUILD: ${FAILED[*]}"
  exit 1
fi
echo "=== All servers installed ==="

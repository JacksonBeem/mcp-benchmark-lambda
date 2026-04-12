# Per-Server Lambda Scaffold

This directory is the home for the one-Lambda-per-server deployment mode.

Planned contents:
- `template.generated.yaml`: generated SAM template for the per-server stack
- `buildspec.sh`: runtime staging/build flow for one server per function
- `runtime/<slug>/`: staged runtime payloads
- `manifests/<slug>.tool-manifest.json`: static one-server discovery manifests

Current status:
- deployment profile scaffold exists at `sam/profiles/per_server.json`
- harness can now read SAM deployments generically by route prefix instead of assuming only `light|medium|heavy`
- template generation is available via:
  - `python sam/per_server/generate_template.py`
- per-server static manifest generation is available via:
  - `python sam/per_server/build_static_tool_manifests.py`
- runtime staging/build flow is available via:
  - `bash sam/per_server/buildspec.sh`
- next implementation step:
  - validate staged per-server runtimes with a small 3-server pilot before a full 30-function build/deploy

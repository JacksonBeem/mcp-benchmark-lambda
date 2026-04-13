# MCP Benchmark (Prompt 1)

Local foundation for benchmarking MCP servers across infrastructure substrates.

This repository contains:
- A TypeScript stdio bridge (`wrapper/`) that adapts MCP stdio servers.
- A Python local harness (`harness/`) that executes tool calls and records JSONL.
- Deterministic payload fixtures (`fixtures/`).
- Server installation scripts (`servers/`) for PoC and full sets.
- AWS deployment assets (`sam/`) for Lambda + EC2.
- Orchestration utilities (`orchestrator/`) for health checks and cold-start forcing.

## Structure

```text
mcp-benchmark/
├── CLAUDE.md
├── README.md
├── pyproject.toml
├── requirements.txt
├── wrapper/
├── servers/
├── harness/
├── fixtures/
├── logs/
└── results/
```

## Quick Start

1. Install Python dependencies:
```bash
python -m pip install -r requirements.txt
```

2. Install wrapper dependencies:
```bash
cd wrapper
npm install
npm run build
```

3. Clone/build PoC servers:
```bash
cd ../servers
bash install-poc.sh
```

Registry-driven install options:
```bash
bash servers/install-poc.sh   # PoC subset from servers/registry.yaml
bash servers/install-all.sh   # All registered servers from servers/registry.yaml
```

4. Run TypeScript tests:
```bash
cd ../wrapper
npx vitest run
```

5. Validate locally:
```bash
cd ..
python -m harness.cli validate
```

6. Run baseline:
```bash
python -m harness.cli baseline --iterations 5
```

7. Audit all registered MCP servers (compatibility matrix):
```bash
python -m harness.cli compatibility-audit
```

This reads `servers/registry.yaml` and writes:
- `results/compatibility_matrix.json` (machine-readable matrix)
- `logs/local/compatibility/*.jsonl` (one probe log per server)

Audit the deployed Lambda MCP transport directly:
```bash
python -m harness.cli deployed-compatibility --endpoint https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod
```

This writes:
- `results/deployed_compatibility_matrix.json` (machine-readable deployed pass/fail matrix)
- includes per-tier MCP transport health for `light`, `medium`, and `heavy`

## Current Lambda Workflow

Use this when you want to rebuild the current Lambda MCP stack, deploy it, and verify that the
`light`, `medium`, and `heavy` MCP endpoints are healthy.

1. Build runtime payloads and wrapper output:
```bash
bash sam/poc/buildspec.sh
```

2. Build the SAM application:
```powershell
sam build --template-file sam/poc/template.yaml
```

If you need containerized SAM builds on Windows:
```powershell
sam build --template-file sam/poc/template.yaml --use-container
```

3. Deploy the stack:
```powershell
sam deploy --template-file .aws-sam/build/template.yaml --stack-name mcp-benchmark --region us-east-1 --capabilities CAPABILITY_IAM --resolve-s3
```

4. Get the deployed API endpoint:
```powershell
aws cloudformation describe-stacks --stack-name mcp-benchmark --region us-east-1 --query "Stacks[0].Outputs[?OutputKey=='ApiEndpoint'].OutputValue" --output text
```

5. Run the deployed MCP compatibility sweep:
```bash
python -m harness.cli deployed-compatibility --endpoint https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod
```

6. Run the deployed evaluation harness across assigned servers:
```bash
python -m harness.cli deployed-eval --endpoint https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod --mode auto
```

Probe-only evaluation:
```bash
python -m harness.cli deployed-eval --endpoint https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod --mode probe
```

Chain-only evaluation:
```bash
python -m harness.cli deployed-eval --endpoint https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod --mode chain
```

Target a single deployed server:
```bash
python -m harness.cli deployed-eval --endpoint https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod --mode auto --server arxiv-mcp-server
```

Include Lambda config and CloudWatch REPORT metrics in the evaluation report:
```bash
python -m harness.cli deployed-eval --endpoint https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod --mode auto --lambda-metrics --aws-region us-east-1
```

This writes:
- `results/deployed_chain_report.json` (machine-readable deployed scenario/probe report)
- per-step request/response sizes, durations, and tool outputs
- optional Lambda config plus CloudWatch-derived duration, billed duration, init duration, and memory metrics

7. Check the three MCP transport endpoints directly:
```bash
curl.exe -i -I "https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod/light/mcp"
curl.exe -i -I "https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod/medium/mcp"
curl.exe -i -I "https://YOUR_API_ID.execute-api.us-east-1.amazonaws.com/prod/heavy/mcp"
```

8. Tail CloudWatch logs while debugging a tier:
```powershell
aws logs tail /aws/lambda/mcp-bench-light --since 10m --follow --region us-east-1
aws logs tail /aws/lambda/mcp-bench-medium --since 10m --follow --region us-east-1
aws logs tail /aws/lambda/mcp-bench-heavy --since 10m --follow --region us-east-1
```

9. Verify deployed timeout and memory settings:
```powershell
aws lambda get-function-configuration --function-name mcp-bench-light --region us-east-1 --query "{Timeout:Timeout,MemorySize:MemorySize}"
aws lambda get-function-configuration --function-name mcp-bench-medium --region us-east-1 --query "{Timeout:Timeout,MemorySize:MemorySize}"
aws lambda get-function-configuration --function-name mcp-bench-heavy --region us-east-1 --query "{Timeout:Timeout,MemorySize:MemorySize}"
```

Notes:
- The current template sets all benchmark Lambdas to the maximum timeout of `900` seconds.
- `sam/poc/template.yaml` is the source of truth for which servers are assigned to each tier.
- `results/deployed_compatibility_matrix.json` is the best current source of truth for live Lambda MCP health.
- `results/deployed_chain_report.json` is the best current source of truth for deployed tool-call and chained-scenario behavior.

Generate deployment manifests from the same registry source:
```bash
python servers/registry_tools.py manifest --profile poc --output results/deployment_manifest_poc.json
python servers/registry_tools.py manifest --profile all --output results/deployment_manifest_all.json
```

Generate `MCP_SERVERS` env strings for Light/Medium/Heavy from a manifest:
```bash
python servers/registry_tools.py lambda-env --manifest results/deployment_manifest_poc.json --output results/lambda_env_from_manifest_poc.json --node-only
python servers/registry_tools.py lambda-env --manifest results/deployment_manifest_all.json --output results/lambda_env_from_manifest_all.json --node-only
```

Apply generated env strings into `sam/poc/template.yaml` automatically:
```bash
python servers/registry_tools.py apply-template-env --env-json results/lambda_env_from_manifest_poc.json --template sam/poc/template.yaml
```

## Prompt 2 Commands

Build PoC deployment artifacts:

```bash
bash sam/poc/buildspec.sh
```

This script now stages runtime-only Lambda payloads under `sam/poc/runtime/`
to avoid packaging the entire repository (which exceeds Lambda zip size limits),
and it derives which servers to stage directly from `MCP_SERVERS` in `sam/poc/template.yaml`.
Run `bash sam/poc/buildspec.sh` before `sam deploy`.

If `bash` cannot find `sam` on Windows, run this from PowerShell instead:

```powershell
sam build --template-file sam/poc/template.yaml --use-container
```

Deploy PoC stack:

```bash
cd sam/poc
sam deploy --guided
```

Provision EC2 benchmark target:

```bash
python sam/ec2/provision.py --config-name G_micro --repo-url <repo-url> --key-name <keypair> --harness-ip <your-ip> --server-profile all
```

Provision EC2 MCP benchmark target with both a shared 30-server route and Lambda-mirrored tiered routes:

```bash
python sam/ec2/provision.py --config-name G_micro --repo-url <repo-url> --key-name <keypair> --harness-ip <your-ip> --server-profile all --transport mcp --layout both
```

Verify the EC2 MCP routes after provision:

```bash
python orchestrator/ec2_mcp_health.py --endpoint http://<ec2-ip>:3000 --layout both
```

Generate local EC2 MCP route configs and a synthetic harness template without provisioning:

```bash
python servers/registry_tools.py ec2-config --profile all --layout shared --output results/ec2_route_config_all_shared.json --template-output results/ec2_template_all_shared.yaml
python servers/registry_tools.py ec2-config --profile all --layout tiered --output results/ec2_route_config_all_tiered.json --template-output results/ec2_template_all_tiered.yaml
```

Run the current deployed evaluation harness against the EC2 shared MCP endpoint:

```bash
python -m harness.cli deployed-eval --endpoint http://<ec2-ip>:3000 --registry servers/registry.yaml --template results/ec2_template_all_shared.yaml --mode auto --output results/deployed_chain_report_ec2_shared.json
```

Run the current deployed evaluation harness against the EC2 tiered MCP endpoints:

```bash
python -m harness.cli deployed-eval --endpoint http://<ec2-ip>:3000 --registry servers/registry.yaml --template results/ec2_template_all_tiered.yaml --mode auto --output results/deployed_chain_report_ec2_tiered.json
```

Run deployment health checks:

```bash
python orchestrator/health_check.py --lambda-endpoint <api-url> --ec2-endpoint <ec2-url>
```

## Prompt 3 Commands

Generate all benchmark fixtures:

```bash
python fixtures/generator.py
```

Run full orchestrator:

```bash
python orchestrator/run_all.py --lambda-endpoint <api-url> --ec2-endpoint <ec2-url>
```

Generate analysis report from raw data:

```bash
python -c "from pathlib import Path; from analysis.report import generate_report; print(generate_report(Path('results/raw')))"
```

## Contracts

The following are contract artifacts for Prompts 2 and 3:
- `wrapper/src/stdio-bridge.ts`
- `harness/models.py`
- `harness/recorder.py`
- `fixtures/tool_payloads.py`

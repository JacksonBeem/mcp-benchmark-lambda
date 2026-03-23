# MCP Server Performance Profiler

## What this project does
Profiles the performance of 28 MCP-Bench servers deployed on AWS Lambda (7 configurations) and EC2.
Collects execution duration, response payload size, and server-side CPU time for every tool call.
Outputs raw JSONL data and aggregated summary statistics. Does NOT perform tier classification.

## Language rules
- TypeScript (Node.js 20) for the profiling harness and MCP server code
- Python 3.12+ for the analysis pipeline only
- Use undici for all HTTP in TypeScript (no axios, no node-fetch)
- Use pandas for all data manipulation in Python
- Use pathlib.Path in Python, never os.path

## Code style
- TypeScript: Prettier, 2-space indent, strict mode
- Python: Black formatter, 88 char line length, isort for imports
- Type hints required on all Python function signatures
- Strict TypeScript: noEmit, strict, noUncheckedIndexedAccess
- No bare except clauses - always catch specific exceptions
- Docstrings on all public functions (Google style for Python, JSDoc for TypeScript)

## Testing
- TypeScript: vitest
- Python: pytest + pytest-asyncio
- Run TS tests: `cd harness && npx vitest run`
- Run Python tests: `cd analysis && pytest -xvs`

## Project structure
- servers/ - Instrumented MCP-Bench server forks (28 servers, TypeScript + Python)
- harness/ - TypeScript profiling harness (SSE client, rate limiter, JSONL writer)
- infra/ - AWS SAM templates for all 7 Lambda configs + EC2
- analysis/ - Python pipeline for metric aggregation and plotting
- profiling_data/ - Raw JSONL output (gitignored)
- results/ - Aggregated CSVs and plots

## Key decisions
- JSONL is canonical data format (one record per tool call)
- 10 warmup calls + 100 measurement calls per tool per environment
- 2-second pause between warmup and measurement
- Fixtures are static, version-controlled, never time-varying
- __profiling CPU metadata is the only server modification
- EC2 baseline: all 28 servers on one t3.medium via PM2 + nginx
- Rate limits enforced per-server based on MCP-Bench Table 8

## AWS specifics
- Region: us-east-1
- Lambda runtime: Node.js 20, arm64
- EC2: Amazon Linux 2023, t3.medium
- SAM CLI for all deployment (no CDK)
- Provisioned concurrency = 0 for configs A/B/C (measuring cold starts)
- Provisioned concurrency = 1 for configs D/F (warm-only baseline)

## Common commands
- Deploy config A: `cd infra && sam build -t template-config-a.yaml && sam deploy -t template-config-a.yaml`
- Deploy all: `./infra/scripts/deploy_all.sh`
- Health check: `./infra/scripts/health_check.sh`
- Profile one server: `cd harness && npx ts-node src/cli.ts profile --server wikipedia --endpoint <url> --environment lambda-config-a --output ../profiling_data/lambda-config-a/wikipedia.jsonl`
- Profile all: `cd harness && npx ts-node src/cli.ts profile-all --config-endpoints ./config-endpoints.json --environment lambda-config-a --output-dir ../profiling_data/lambda-config-a/`
- Run analysis: `cd analysis && python -m analysis.pipeline --input-dir ../profiling_data/lambda-config-a/ --output-dir ../results/lambda-config-a/`
- Compare environments: `cd analysis && python -m analysis.compare --environments lambda-config-a,ec2 --input-base ../profiling_data/ --output-dir ../results/comparison/`
- Teardown all: `./infra/scripts/teardown_all.sh`
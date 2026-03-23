"""
Master orchestrator. Runs the complete benchmark pipeline.
Implements phased execution from experiment design.
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from uuid import uuid4

import click

if __package__ is None or __package__ == "":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@click.command()
@click.option("--lambda-endpoint", required=True)
@click.option("--ec2-endpoint", required=True)
@click.option("--output-dir", default="results/raw", show_default=True)
@click.option("--skip-deploy", is_flag=True, help="Skip deployment steps (already deployed).")
@click.option("--stack-name", default="mcp-bench-poc", show_default=True)
@click.option("--short-idle", is_flag=True, help="Use short idle windows for burst testing.")
def run_all(
    lambda_endpoint: str,
    ec2_endpoint: str,
    output_dir: str,
    skip_deploy: bool,
    stack_name: str,
    short_idle: bool,
) -> None:
    """Execute the complete benchmark pipeline."""
    asyncio.run(
        _run_all(
            lambda_endpoint=lambda_endpoint.rstrip("/"),
            ec2_endpoint=ec2_endpoint.rstrip("/"),
            output_dir=Path(output_dir),
            skip_deploy=skip_deploy,
            stack_name=stack_name,
            short_idle=short_idle,
        )
    )


async def _run_all(
    lambda_endpoint: str,
    ec2_endpoint: str,
    output_dir: Path,
    skip_deploy: bool,
    stack_name: str,
    short_idle: bool,
) -> None:
    del skip_deploy  # Deployment is managed in Prompt 2 scripts.

    from analysis.report import generate_report
    from analysis.tier_validation import validate_tiers
    from fixtures.generator import generate_all, generate_calls
    from harness.runner import BenchmarkRunner
    from orchestrator.cold_start_inducer import force_cold_start_impl
    from orchestrator.health_check import check_all
    from orchestrator.interleaver import alternating_platform_order

    project_root = Path(__file__).resolve().parents[1]
    fixture_dir = project_root / "fixtures" / "poc"
    pilot_dir = project_root / "results" / "pilot"
    output_dir = output_dir if output_dir.is_absolute() else project_root / output_dir

    output_dir.mkdir(parents=True, exist_ok=True)
    pilot_dir.mkdir(parents=True, exist_ok=True)

    # Phase 1: fixture generation
    print("=== Phase 1: Fixture generation ===")
    generate_all()
    print("Fixtures generated.\n")

    # Phase 2: health checks
    print("=== Phase 2: Health check ===")
    endpoints = {"lambda": lambda_endpoint, "ec2": ec2_endpoint}
    await check_all(endpoints)
    print("All endpoints healthy.\n")

    # Phase 2: pilot benchmark for tier validation (50 requests/tool/platform)
    print("=== Phase 2: Pilot benchmark ===")
    pilot_calls = generate_calls(iterations_per_tool=50)
    pilot_fixture = fixture_dir / "pilot_50.json"
    pilot_fixture.write_text(
        json.dumps(
            {
                "scenario": "sequential",
                "concurrency": 1,
                "iterations_per_tool": 50,
                "calls": [call.model_dump() for call in pilot_calls],
                "seed": 42,
                "generated_at": "2026-01-01T00:00:00",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    for platform, url in endpoints.items():
        runner = BenchmarkRunner(
            config="poc_tier", platform=platform, endpoint_url=url, output_dir=pilot_dir
        )
        await runner.run_sequential(pilot_fixture)
        await runner.close()

    tier_results = validate_tiers(pilot_dir)
    reclassified = tier_results[tier_results["reclassified"]]
    if not reclassified.empty:
        print(f"RECLASSIFIED {len(reclassified)} tools:")
        print(
            reclassified[
                ["server_name", "tool_name", "tier_hypothesis", "tier_empirical"]
            ].to_string(index=False)
        )
    print()

    batch_index = 0

    # Phase 3a: sequential baseline
    print("=== Phase 3a: Sequential baseline ===")
    batch_id = str(uuid4())
    for platform, url in alternating_platform_order(endpoints, batch_index):
        runner = BenchmarkRunner("poc_tier", platform, url, output_dir)
        await runner.run_sequential(fixture_dir / "sequential.json", batch_id=batch_id)
        await runner.close()
    batch_index += 1

    # Phase 3b: forced cold starts (Lambda)
    print("=== Phase 3b: Cold start tests (Lambda) ===")
    cold_calls = generate_calls(iterations_per_tool=1)
    cold_fixture = fixture_dir / "cold_forced.json"
    cold_fixture.write_text(
        json.dumps(
            {
                "scenario": "sequential",
                "concurrency": 1,
                "iterations_per_tool": 1,
                "calls": [call.model_dump() for call in cold_calls],
                "seed": 42,
                "generated_at": "2026-01-01T00:00:00",
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    lambda_runner = BenchmarkRunner("poc_tier", "lambda", endpoints["lambda"], output_dir)
    for i in range(10):
        print(f"  Forced cold start {i + 1}/10...")
        force_cold_start_impl(stack_name=stack_name)
        # Mark these runs with dedicated batch ids; cold tagging is handled heuristically in runner.
        await lambda_runner.run_sequential(cold_fixture, batch_id=str(uuid4()))
    await lambda_runner.close()
    print()

    # Phase 3c: parallel load
    print("=== Phase 3c: Parallel load ===")
    for concurrency in [5, 10, 25, 50]:
        batch_id = str(uuid4())
        for platform, url in alternating_platform_order(endpoints, batch_index):
            fixture = fixture_dir / f"parallel_{concurrency:02d}.json"
            if not fixture.exists():
                continue
            runner = BenchmarkRunner("poc_tier", platform, url, output_dir)
            await runner.run_parallel(fixture, concurrency=concurrency, batch_id=batch_id)
            await runner.close()
        batch_index += 1
    print()

    # Phase 3d: burst
    print("=== Phase 3d: Burst pattern ===")
    batch_id = str(uuid4())
    initial_idle = 15 if short_idle else 900
    between_idle = 10 if short_idle else 300
    for platform, url in alternating_platform_order(endpoints, batch_index):
        runner = BenchmarkRunner("poc_tier", platform, url, output_dir)
        await runner.run_burst(
            fixture_dir / "burst.json",
            batch_id=batch_id,
            initial_idle_s=initial_idle,
            between_burst_idle_s=between_idle,
            bursts=5,
        )
        await runner.close()
    batch_index += 1
    print()

    # Phase 3e: ramp
    print("=== Phase 3e: Throughput ramp ===")
    batch_id = str(uuid4())
    for platform, url in alternating_platform_order(endpoints, batch_index):
        runner = BenchmarkRunner("poc_tier", platform, url, output_dir)
        await runner.run_ramp(fixture_dir / "ramp.json", baseline_p99=200.0, batch_id=batch_id)
        await runner.close()
    print()

    # Phase 4: analysis + report
    print("=== Phase 4: Analysis ===")
    report_path = generate_report(output_dir)
    print(f"Report written to {report_path}")
    print("=== COMPLETE ===")


if __name__ == "__main__":
    run_all()

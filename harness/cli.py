from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any
from uuid import uuid4

import click

from harness.local_runner import list_local_tools, run_local_test
from harness.models import ToolCall

SERVER_COMMAND_CANDIDATES: dict[str, list[str]] = {
    "math-mcp": [
        "node servers/math-mcp/build/index.js",
    ],
    "fruityvice-mcp": [
        "python servers/fruityvice-mcp/server.py",
    ],
    "weather_mcp": [
        "python servers/weather_mcp/server.py",
    ],
    "mcp-server-nationalparks": [
        "node servers/mcp-server-nationalparks/build/index.js",
    ],
    "wikipedia-mcp": [
        "python servers/wikipedia-mcp/run_stdio.py",
    ],
    "okx-mcp": [
        "node servers/okx-mcp/build/index.js",
    ],
    "huggingface-mcp-server": [
        "python servers/huggingface-mcp-server/src/huggingface/server.py",
    ],
    "paper-search-mcp": [
        "python servers/paper-search-mcp/run_stdio.py",
    ],
    "nasa-mcp": [
        "python servers/nasa-mcp/run_stdio.py",
    ],
    "biomcp": [
        "biomcp serve",
        "python -m biomcp",
    ],
}

TOOL_ALIASES: dict[str, dict[str, list[str]]] = {
    "math-mcp": {"add": ["add"]},
    "fruityvice-mcp": {"get_fruit": ["get_fruit_nutrition"]},
    "weather_mcp": {"get_current_weather": ["get_current_weather_tool", "get_live_temp"]},
    "mcp-server-nationalparks": {"search_parks": ["findParks"]},
    "wikipedia-mcp": {"search_articles": ["search_wikipedia", "wikipedia_search_wikipedia"]},
    "okx-mcp": {"get_ticker": ["get_price"]},
    "huggingface-mcp-server": {"search_models": ["search-models"]},
    "paper-search-mcp": {"search_papers": ["search_papers"]},
    "nasa-mcp": {"get_apod": ["get_astronomy_picture_of_day"]},
    "biomcp": {"search_trials": ["search_trial", "search_trials"]},
}


@click.group()
def main() -> None:
    """MCP Benchmark Harness."""


def _adapt_payload(
    server_name: str,
    actual_tool_name: str,
    payload: dict[str, object],
) -> dict[str, object]:
    adapted = dict(payload)

    if server_name == "fruityvice-mcp" and actual_tool_name == "get_fruit_nutrition":
        if "name" in adapted and "fruit_name" not in adapted:
            adapted["fruit_name"] = adapted["name"]
            adapted.pop("name", None)

    if server_name == "mcp-server-nationalparks" and actual_tool_name == "findParks":
        if "query" in adapted and "q" not in adapted:
            adapted["q"] = adapted["query"]
            adapted.pop("query", None)

    if server_name == "okx-mcp" and actual_tool_name == "get_price":
        if "symbol" in adapted and "instrument" not in adapted:
            adapted["instrument"] = adapted["symbol"]
            adapted.pop("symbol", None)

    if server_name == "paper-search-mcp" and actual_tool_name == "search_papers":
        if "limit" in adapted and "max_results_per_source" not in adapted:
            adapted["max_results_per_source"] = adapted["limit"]
            adapted.pop("limit", None)

    return adapted


async def _resolve_server_runtime(
    server_name: str,
) -> tuple[str | None, list[str], str | None]:
    commands = SERVER_COMMAND_CANDIDATES.get(
        server_name,
        [f"node servers/{server_name}/build/index.js"],
    )
    errors: list[str] = []

    for command in commands:
        tools, error = await list_local_tools(command)
        if error is None:
            return command, tools, None
        errors.append(f"{command}: {error}")

    return None, [], "; ".join(errors) if errors else "No command candidates"


def _resolve_tool_name(
    server_name: str,
    logical_tool_name: str,
    available_tools: list[str],
) -> str | None:
    alias_candidates = TOOL_ALIASES.get(server_name, {}).get(logical_tool_name, [logical_tool_name])
    for candidate in alias_candidates:
        if candidate in available_tools:
            return candidate
    return None


@main.command()
@click.option("--output-dir", type=click.Path(path_type=Path), default=Path("logs/local"))
def validate(output_dir: Path) -> None:
    """Phase 0: Validate all PoC servers locally."""
    asyncio.run(_validate_impl(output_dir))


async def _validate_impl(output_dir: Path) -> None:
    from fixtures.tool_payloads import POC_TOOLS

    run_id = str(uuid4())
    output_dir.mkdir(parents=True, exist_ok=True)
    passed: list[str] = []
    failed: list[str] = []
    skipped: list[str] = []

    runtime_cache: dict[str, tuple[str | None, list[str], str | None]] = {}

    for tool_key, config in POC_TOOLS.items():
        server_name, logical_tool_name = tool_key.split("/", maxsplit=1)

        if server_name not in runtime_cache:
            runtime_cache[server_name] = await _resolve_server_runtime(server_name)

        server_cmd, available_tools, runtime_error = runtime_cache[server_name]
        fq_tool = f"{server_name}/{logical_tool_name}"

        if not server_cmd:
            skipped.append(f"{fq_tool}: runtime unavailable ({runtime_error})")
            click.echo(f"  SKIP  {fq_tool}: runtime unavailable")
            continue

        actual_tool_name = _resolve_tool_name(server_name, logical_tool_name, available_tools)
        if not actual_tool_name:
            skipped.append(
                f"{fq_tool}: tool not found. available={', '.join(available_tools) if available_tools else '(none)'}"
            )
            click.echo(f"  SKIP  {fq_tool}: tool alias not available")
            continue

        payload = _adapt_payload(
            server_name=server_name,
            actual_tool_name=actual_tool_name,
            payload=config["payloads"][0],
        )

        calls = [
            ToolCall(
                server_name=server_name,
                tool_name=actual_tool_name,
                payload=payload,
                tier_hypothesis=config["tier_hypothesis"],
            )
        ]

        records = await run_local_test(
            server_name=server_name,
            server_command=server_cmd,
            tool_calls=calls,
            output_path=output_dir / f"validate_{server_name}.jsonl",
            run_id=run_id,
        )

        for record in records:
            if record.status == 200:
                passed.append(fq_tool)
                click.echo(
                    f"  PASS  {fq_tool} ({record.t_total_ms:.0f}ms, {record.payload_bytes}B)"
                )
            else:
                failed.append(f"{fq_tool}: {record.error}")
                click.echo(f"  FAIL  {fq_tool}: {record.error}")

    click.echo(f"\n{len(passed)} passed, {len(failed)} failed, {len(skipped)} skipped")


@main.command()
@click.option("--iterations", type=int, default=5, show_default=True)
@click.option("--output-dir", type=click.Path(path_type=Path), default=Path("logs/local"))
def baseline(iterations: int, output_dir: Path) -> None:
    """Phase 0: Run local baseline to measure wrapper overhead."""
    if iterations < 1:
        raise click.BadParameter("--iterations must be >= 1")
    asyncio.run(_baseline_impl(iterations, output_dir))


async def _baseline_impl(iterations: int, output_dir: Path) -> None:
    from fixtures.tool_payloads import POC_TOOLS

    click.echo(f"Running {iterations} iterations per tool for local baseline...")
    run_id = str(uuid4())
    output_dir.mkdir(parents=True, exist_ok=True)

    total = 0
    success = 0
    skipped = 0

    runtime_cache: dict[str, tuple[str | None, list[str], str | None]] = {}

    for tool_key, config in POC_TOOLS.items():
        server_name, logical_tool_name = tool_key.split("/", maxsplit=1)

        if server_name not in runtime_cache:
            runtime_cache[server_name] = await _resolve_server_runtime(server_name)

        server_cmd, available_tools, runtime_error = runtime_cache[server_name]
        fq_tool = f"{server_name}/{logical_tool_name}"

        if not server_cmd:
            skipped += iterations
            click.echo(f"  SKIP  {fq_tool}: runtime unavailable ({runtime_error})")
            continue

        actual_tool_name = _resolve_tool_name(server_name, logical_tool_name, available_tools)
        if not actual_tool_name:
            skipped += iterations
            click.echo(f"  SKIP  {fq_tool}: tool alias not available")
            continue

        payloads = config["payloads"]
        calls: list[ToolCall] = []
        for i in range(iterations):
            payload = _adapt_payload(
                server_name=server_name,
                actual_tool_name=actual_tool_name,
                payload=payloads[i % len(payloads)],
            )
            calls.append(
                ToolCall(
                    server_name=server_name,
                    tool_name=actual_tool_name,
                    payload=payload,
                    tier_hypothesis=config["tier_hypothesis"],
                )
            )

        output_file = output_dir / f"baseline_{server_name}_{logical_tool_name}.jsonl"
        records = await run_local_test(
            server_name=server_name,
            server_command=server_cmd,
            tool_calls=calls,
            output_path=output_file,
            run_id=run_id,
        )

        tool_success = sum(record.status == 200 for record in records)
        total += len(records)
        success += tool_success
        click.echo(f"  {fq_tool}: {tool_success}/{len(records)} success")

    click.echo(f"\nBaseline complete: {success}/{total} successful calls ({skipped} skipped)")


@main.command(name="compatibility-audit")
@click.option(
    "--registry",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    default=Path("servers/registry.yaml"),
    show_default=True,
)
@click.option(
    "--output",
    type=click.Path(path_type=Path, dir_okay=False),
    default=Path("results/compatibility_matrix.json"),
    show_default=True,
)
@click.option(
    "--probe-logs-dir",
    type=click.Path(path_type=Path, file_okay=False),
    default=Path("logs/local/compatibility"),
    show_default=True,
)
@click.option("--timeout-s", type=float, default=25.0, show_default=True)
@click.option("--run-index", type=int, default=0, show_default=True)
def compatibility_audit(
    registry: Path,
    output: Path,
    probe_logs_dir: Path,
    timeout_s: float,
    run_index: int,
) -> None:
    """
    Run compatibility probes against all servers in servers/registry.yaml.
    Emits a machine-readable matrix for implementation planning.
    """
    from harness.compatibility_audit import run_compatibility_audit_sync

    report = run_compatibility_audit_sync(
        registry_path=registry,
        output_path=output,
        probe_logs_dir=probe_logs_dir,
        timeout_s=timeout_s,
        run_index=run_index,
    )
    click.echo(f"Compatibility audit written to: {output}")
    click.echo(f"Total servers: {report.total_servers}")
    for status, count in sorted(report.status_counts.items()):
        click.echo(f"  {status}: {count}")


@main.command(name="deployed-compatibility")
@click.option("--endpoint", required=True, type=str)
@click.option(
    "--registry",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    default=Path("servers/registry.yaml"),
    show_default=True,
)
@click.option(
    "--template",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    default=Path("sam/poc/template.yaml"),
    show_default=True,
)
@click.option(
    "--output",
    type=click.Path(path_type=Path, dir_okay=False),
    default=Path("results/deployed_compatibility_matrix.json"),
    show_default=True,
)
@click.option("--run-index", type=int, default=0, show_default=True)
def deployed_compatibility(
    endpoint: str,
    registry: Path,
    template: Path,
    output: Path,
    run_index: int,
) -> None:
    """
    Probe the deployed MCP transport directly via the routes assigned in the SAM template.
    Writes a stable pass/fail matrix for the current cloud deployment.
    """
    from harness.deployed_compatibility import run_deployed_compatibility_audit_sync

    report = run_deployed_compatibility_audit_sync(
        endpoint_url=endpoint,
        registry_path=registry,
        template_path=template,
        output_path=output,
        run_index=run_index,
    )
    click.echo(f"Deployed compatibility report written to: {output}")
    click.echo(f"Endpoint: {endpoint}")
    if report.deployment_mode:
        click.echo(f"Deployment mode: {report.deployment_mode}")
    click.echo(f"Run index: {report.run_index}")
    click.echo(f"Total servers: {report.total_servers}")
    for tier_status in report.tier_transport:
        click.echo(
            f"  tier={tier_status.tier} head={tier_status.head_status} "
            f"init={tier_status.initialize_status} list={tier_status.list_status} "
            f"tools={tier_status.tool_count}"
        )
    for status, count in sorted(report.status_counts.items()):
        click.echo(f"  {status}: {count}")


@main.command(name="deployed-eval")
@click.option("--endpoint", required=True, type=str)
@click.option(
    "--registry",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    default=Path("servers/registry.yaml"),
    show_default=True,
)
@click.option(
    "--template",
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    default=Path("sam/poc/template.yaml"),
    show_default=True,
)
@click.option(
    "--output",
    type=click.Path(path_type=Path, dir_okay=False),
    default=Path("results/deployed_chain_report.json"),
    show_default=True,
)
@click.option(
    "--mode",
    type=click.Choice(["auto", "probe", "chain"], case_sensitive=False),
    default="auto",
    show_default=True,
    help="auto: use built-in chains when available and probe fallback for the rest.",
)
@click.option(
    "--server",
    "servers",
    multiple=True,
    help="Optional slug filter. Repeat to target a subset of deployed servers.",
)
@click.option(
    "--lambda-metrics/--no-lambda-metrics",
    default=False,
    show_default=True,
    help="Enrich the report with Lambda config and CloudWatch REPORT metrics via AWS CLI.",
)
@click.option(
    "--aws-region",
    type=str,
    default="us-east-1",
    show_default=True,
    help="AWS region used when collecting Lambda metrics.",
)
@click.option("--run-index", type=int, default=0, show_default=True)
def deployed_eval(
    endpoint: str,
    registry: Path,
    template: Path,
    output: Path,
    mode: str,
    servers: tuple[str, ...],
    lambda_metrics: bool,
    aws_region: str,
    run_index: int,
) -> None:
    """
    Run deterministic deployed MCP evaluation against every server assigned in the SAM template.
    Supports single-step probes and built-in chained tool scenarios.
    """
    from harness.deployed_chains import run_deployed_chain_report_sync

    report = run_deployed_chain_report_sync(
        endpoint_url=endpoint,
        registry_path=registry,
        template_path=template,
        output_path=output,
        mode=mode,
        include_servers=list(servers),
        lambda_metrics=lambda_metrics,
        aws_region=aws_region,
        run_index=run_index,
    )
    click.echo(f"Deployed evaluation report written to: {output}")
    click.echo(f"Endpoint: {endpoint}")
    if report.deployment_mode:
        click.echo(f"Deployment mode: {report.deployment_mode}")
    click.echo(f"Run index: {report.run_index}")
    click.echo(f"Mode: {mode}")
    click.echo(f"Total servers: {report.total_servers}")
    if report.lambda_metrics_enabled:
        click.echo(f"Lambda metrics region: {aws_region}")
        for metric in report.lambda_metrics:
            click.echo(
                f"  lambda tier={metric.tier} samples={metric.samples} "
                f"mem={metric.configured_memory_mb or 'n/a'}MB "
                f"peak_mem={metric.max_memory_used_max_mb or 'n/a'}MB"
            )
    for status, count in sorted(report.status_counts.items()):
        click.echo(f"  {status}: {count}")


@main.command(name="summarize-deployed-reports")
@click.option(
    "--report",
    "reports",
    multiple=True,
    required=True,
    type=click.Path(path_type=Path, exists=True, dir_okay=False),
    help="Path to a deployed evaluation report JSON. Repeat for multiple runs.",
)
@click.option(
    "--output",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
)
@click.option(
    "--csv-output",
    type=click.Path(path_type=Path, dir_okay=False),
    default=None,
)
@click.option(
    "--config-label",
    type=str,
    default=None,
    help="Optional explicit label for output filenames, e.g. per_server or tiered.",
)
def summarize_deployed_reports_cmd(
    reports: tuple[Path, ...],
    output: Path | None,
    csv_output: Path | None,
    config_label: str | None,
) -> None:
    """Aggregate multiple deployed evaluation reports into a single summary."""
    from harness.report_summary import (
        infer_deployed_report_family,
        write_deployed_report_csv,
        write_deployed_report_summary,
    )

    resolved_label = (config_label or infer_deployed_report_family(list(reports))).strip().lower()
    if not resolved_label:
        resolved_label = "custom"
    resolved_output = output or Path(f"results/deployed_report_summary_{resolved_label}.json")
    resolved_csv_output = csv_output or Path(f"results/reports_aggreated_{resolved_label}.csv")

    summary = write_deployed_report_summary(list(reports), resolved_output)
    write_deployed_report_csv(list(reports), resolved_csv_output)
    click.echo(f"Deployed report summary written to: {resolved_output}")
    click.echo(f"Spreadsheet CSV written to: {resolved_csv_output}")
    click.echo(f"Reports summarized: {summary['total_reports']}")
    click.echo(f"Config label: {summary['config_label']}")
    for status, count in sorted(summary["overall_status_counts"].items()):
        click.echo(f"  {status}: {count}")


if __name__ == "__main__":
    main()

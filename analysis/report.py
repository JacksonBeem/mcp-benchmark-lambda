"""
Report generation pipeline.
Loads raw benchmark JSONL, computes metrics, renders charts, and writes Markdown report.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import jinja2
import orjson
import pandas as pd

from analysis.charts import generate_all_charts
from analysis.cost_model import compute_crossovers
from analysis.metrics import (
    compute_cold_metrics,
    compute_error_metrics,
    compute_throughput_ceiling,
    compute_warm_metrics,
)
from analysis.tier_validation import validate_tiers

THREATS_TO_VALIDITY = [
    "Upstream API variability can dominate infrastructure latency for externally backed tools.",
    "Internet path jitter and regional routing differences can introduce cross-platform noise.",
    "Lambda cold starts and EC2 background workload behavior vary over time and cannot be perfectly controlled.",
    "PoC server implementation quality may influence outcomes independently of hosting substrate.",
]

RAW_COLUMNS = [
    "ts",
    "run_id",
    "batch_id",
    "config",
    "platform",
    "server_name",
    "tool_name",
    "tier",
    "tier_hypothesis",
    "scenario",
    "concurrency",
    "cold",
    "cold_method",
    "t_connect_ms",
    "t_first_byte_ms",
    "t_total_ms",
    "status",
    "payload_bytes",
    "error",
    "upstream_rate_limited",
    "memory_mb",
]


def _load_jsonl_records(directory: Path) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    if not directory.exists():
        return records
    for jsonl_file in sorted(directory.glob("*.jsonl")):
        for line in jsonl_file.read_bytes().split(b"\n"):
            if line.strip():
                records.append(cast(dict[str, Any], orjson.loads(line)))
    return records


def _to_markdown_table(df: pd.DataFrame, max_rows: int = 20) -> str:
    if df.empty:
        return "_No data_"
    return str(df.head(max_rows).to_markdown(index=False))


def _build_executive_summary(warm_metrics: pd.DataFrame, throughput_ceiling: pd.DataFrame) -> str:
    if warm_metrics.empty:
        return "Insufficient data to determine a platform winner."

    seq = warm_metrics[warm_metrics["scenario"] == "sequential"]
    if seq.empty:
        return "Sequential baseline data is unavailable; winner cannot be determined."

    grouped = seq.groupby(["platform"])["p99_ms"].mean().sort_values()
    fastest_platform = str(grouped.index[0]) if not grouped.empty else "unknown"

    if throughput_ceiling.empty:
        return (
            f"{fastest_platform} shows the best average sequential p99 latency in collected data."
        )

    ceiling_summary = (
        throughput_ceiling.groupby("platform")["max_req_s"].mean().sort_values(ascending=False)
    )
    highest_throughput_platform = (
        str(ceiling_summary.index[0]) if not ceiling_summary.empty else fastest_platform
    )
    return (
        f"{fastest_platform} leads on average sequential p99 latency, while "
        f"{highest_throughput_platform} shows the strongest throughput ceiling."
    )


def generate_report(raw_data_dir: Path) -> Path:
    project_root = Path(__file__).resolve().parents[1]
    charts_dir = project_root / "results" / "charts"
    reports_dir = project_root / "results" / "reports"
    pilot_dir = project_root / "results" / "pilot"

    reports_dir.mkdir(parents=True, exist_ok=True)
    charts_dir.mkdir(parents=True, exist_ok=True)

    records = _load_jsonl_records(raw_data_dir)
    if records:
        df = pd.DataFrame(records)
    else:
        df = pd.DataFrame(columns=RAW_COLUMNS)

    warm_metrics = compute_warm_metrics(df)
    cold_metrics = compute_cold_metrics(df)
    error_metrics = compute_error_metrics(df)
    throughput_ceiling = compute_throughput_ceiling(df)

    tier_validation_df = validate_tiers(pilot_dir)
    crossovers = pd.DataFrame(compute_crossovers(df))

    generate_all_charts(
        raw_df=df,
        warm_metrics=warm_metrics,
        crossovers=crossovers,
        throughput_ceiling=throughput_ceiling,
        tier_validation_df=tier_validation_df,
        output_dir=charts_dir,
    )

    summary_df = warm_metrics.copy()
    summary_path = reports_dir / "summary.csv"
    summary_df.to_csv(summary_path, index=False)

    template_path = project_root / "analysis" / "templates" / "report.md.j2"
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(template_path.parent)),
        autoescape=False,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    template = env.get_template(template_path.name)

    report_body = template.render(
        executive_summary=_build_executive_summary(warm_metrics, throughput_ceiling),
        warm_metrics_table=_to_markdown_table(
            warm_metrics[
                ["platform", "tier", "scenario", "concurrency", "p50_ms", "p99_ms", "count"]
            ].sort_values(["tier", "platform", "scenario", "concurrency"])
        ),
        cold_metrics_table=_to_markdown_table(cold_metrics),
        error_metrics_table=_to_markdown_table(error_metrics),
        throughput_table=_to_markdown_table(throughput_ceiling),
        crossover_table=_to_markdown_table(crossovers),
        tier_validation_table=_to_markdown_table(tier_validation_df),
        threats_to_validity=THREATS_TO_VALIDITY,
        chart_paths=[
            "results/charts/latency_vs_concurrency_light.png",
            "results/charts/latency_vs_concurrency_medium.png",
            "results/charts/latency_vs_concurrency_heavy.png",
            "results/charts/cold_start_distributions.png",
            "results/charts/cost_crossover_curves.png",
            "results/charts/throughput_ceiling.png",
            "results/charts/tier_validation_scatter.png",
        ],
    )

    report_path = reports_dir / "final_report.md"
    report_path.write_text(report_body, encoding="utf-8")
    return report_path

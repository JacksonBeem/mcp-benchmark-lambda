"""
Chart generation for benchmark analysis outputs.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd
import seaborn as sns

from analysis.cost_model import ec2_hourly_cost, lambda_hourly_cost

sns.set_theme(style="whitegrid")


def _save_empty_chart(path: Path, title: str, message: str) -> None:
    fig, ax = plt.subplots(figsize=(10, 6))
    ax.set_title(title)
    ax.text(0.5, 0.5, message, ha="center", va="center")
    ax.set_axis_off()
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def plot_latency_vs_concurrency(warm_metrics: pd.DataFrame, output_dir: Path) -> None:
    for tier in ["light", "medium", "heavy"]:
        path = output_dir / f"latency_vs_concurrency_{tier}.png"
        subset = warm_metrics[
            (warm_metrics["tier"] == tier)
            & (warm_metrics["scenario"].isin(["sequential", "parallel"]))
            & (warm_metrics["platform"].isin(["lambda", "ec2"]))
        ]
        if subset.empty:
            _save_empty_chart(path, f"Latency vs Concurrency ({tier})", "No data available")
            continue

        fig, ax = plt.subplots(figsize=(10, 6))
        sns.lineplot(
            data=subset.sort_values(["platform", "concurrency"]),
            x="concurrency",
            y="p99_ms",
            hue="platform",
            marker="o",
            ax=ax,
        )
        ax.set_title(f"Latency vs Concurrency ({tier})")
        ax.set_xlabel("Concurrency")
        ax.set_ylabel("P99 Latency (ms)")
        fig.tight_layout()
        fig.savefig(path, dpi=300)
        plt.close(fig)


def plot_cold_start_distributions(raw_df: pd.DataFrame, output_dir: Path) -> None:
    path = output_dir / "cold_start_distributions.png"
    subset = raw_df[
        (raw_df["cold"] == True) & (raw_df["cold_method"].isin(["forced", "idle"]))
    ]  # noqa: E712
    if subset.empty:
        _save_empty_chart(path, "Cold Start Distributions", "No forced/idle cold data available")
        return

    fig, ax = plt.subplots(figsize=(10, 6))
    sns.boxplot(data=subset, x="tier", y="t_total_ms", hue="cold_method", ax=ax)
    ax.set_title("Cold Start Distributions")
    ax.set_xlabel("Tier")
    ax.set_ylabel("Latency (ms)")
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def plot_cost_crossover_curves(crossovers: pd.DataFrame, output_dir: Path) -> None:
    path = output_dir / "cost_crossover_curves.png"
    if crossovers.empty:
        _save_empty_chart(path, "Cost Crossover Curves", "No crossover data available")
        return

    fig, axes = plt.subplots(1, 3, figsize=(18, 5), sharey=True)
    tiers = ["light", "medium", "heavy"]

    for idx, tier in enumerate(tiers):
        ax = axes[idx]
        tier_rows = crossovers[crossovers["tier"] == tier]
        if tier_rows.empty:
            ax.set_title(f"{tier} (no data)")
            ax.set_axis_off()
            continue

        avg_duration = float(tier_rows["avg_duration_ms"].iloc[0])
        memory_mb = int(tier_rows["memory_mb"].iloc[0])
        x_values = [10**p for p in range(0, 8)]  # 1 .. 10M req/hr
        lambda_costs = [lambda_hourly_cost(x, memory_mb, avg_duration) for x in x_values]
        ax.plot(x_values, lambda_costs, label=f"Lambda ({memory_mb}MB)")

        for instance_type in ["t3.micro", "t3.small"]:
            ec2_cost = ec2_hourly_cost(instance_type)
            ax.axhline(y=ec2_cost, linestyle="--", label=f"{instance_type} ${ec2_cost:.4f}/hr")
            row = tier_rows[tier_rows["instance_type"] == instance_type]
            if not row.empty:
                crossover = float(row["crossover_req_per_hour"].iloc[0])
                if crossover > 0 and crossover != float("inf"):
                    ax.scatter([crossover], [ec2_cost], s=40)

        ax.set_xscale("log")
        ax.set_title(f"{tier.capitalize()} Tier")
        ax.set_xlabel("Requests per hour (log scale)")
        if idx == 0:
            ax.set_ylabel("Cost per hour (USD)")
        ax.legend(fontsize=8)

    fig.suptitle("Cost Crossover Curves")
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def plot_throughput_ceiling(ceiling_df: pd.DataFrame, output_dir: Path) -> None:
    path = output_dir / "throughput_ceiling.png"
    if ceiling_df.empty:
        _save_empty_chart(path, "Throughput Ceiling", "No ramp data available")
        return

    fig, ax = plt.subplots(figsize=(10, 6))
    sns.barplot(data=ceiling_df, x="tier", y="max_req_s", hue="platform", ax=ax)
    ax.set_title("Throughput Ceiling by Tier")
    ax.set_xlabel("Tier")
    ax.set_ylabel("Max req/s")
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def plot_tier_validation_scatter(tier_validation_df: pd.DataFrame, output_dir: Path) -> None:
    path = output_dir / "tier_validation_scatter.png"
    if tier_validation_df.empty:
        _save_empty_chart(path, "Tier Validation", "No pilot tier validation data available")
        return

    fig, ax = plt.subplots(figsize=(10, 6))
    sns.scatterplot(
        data=tier_validation_df,
        x="median_latency_ms",
        y="median_payload_bytes",
        hue="tier_hypothesis",
        style="tier_empirical",
        s=90,
        ax=ax,
    )
    ax.set_title("Tier Validation: Hypothesis vs Empirical")
    ax.set_xlabel("Median Latency (ms)")
    ax.set_ylabel("Median Payload Size (bytes)")
    fig.tight_layout()
    fig.savefig(path, dpi=300)
    plt.close(fig)


def generate_all_charts(
    raw_df: pd.DataFrame,
    warm_metrics: pd.DataFrame,
    crossovers: pd.DataFrame,
    throughput_ceiling: pd.DataFrame,
    tier_validation_df: pd.DataFrame,
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    plot_latency_vs_concurrency(warm_metrics, output_dir)
    plot_cold_start_distributions(raw_df, output_dir)
    plot_cost_crossover_curves(crossovers, output_dir)
    plot_throughput_ceiling(throughput_ceiling, output_dir)
    plot_tier_validation_scatter(tier_validation_df, output_dir)

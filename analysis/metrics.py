"""
Computes derived metrics from raw JSONL data.
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def compute_warm_metrics(df: pd.DataFrame) -> pd.DataFrame:
    warm = df[
        (df["cold"] == False) & (df["status"] == 200) & (df["upstream_rate_limited"] == False)
    ]  # noqa: E712
    if warm.empty:
        return pd.DataFrame(
            columns=[
                "config",
                "platform",
                "tier",
                "scenario",
                "concurrency",
                "p50_ms",
                "p99_ms",
                "mean_ms",
                "count",
                "error_rate",
                "median_payload_bytes",
            ]
        )

    return (
        warm.groupby(["config", "platform", "tier", "scenario", "concurrency"])
        .agg(
            p50_ms=("t_total_ms", lambda x: np.percentile(x, 50)),
            p99_ms=("t_total_ms", lambda x: np.percentile(x, 99)),
            mean_ms=("t_total_ms", "mean"),
            count=("t_total_ms", "count"),
            error_rate=("status", lambda _: 0.0),
            median_payload_bytes=("payload_bytes", "median"),
        )
        .reset_index()
    )


def compute_cold_metrics(df: pd.DataFrame) -> pd.DataFrame:
    cold = df[(df["cold"] == True) & (df["cold_method"].isin(["forced", "idle"]))]  # noqa: E712
    if cold.empty:
        return pd.DataFrame(
            columns=[
                "config",
                "platform",
                "tier",
                "cold_method",
                "cold_median_ms",
                "cold_p99_ms",
                "cold_count",
            ]
        )

    return (
        cold.groupby(["config", "platform", "tier", "cold_method"])
        .agg(
            cold_median_ms=("t_total_ms", "median"),
            cold_p99_ms=(
                "t_total_ms",
                lambda x: np.percentile(x, 99) if len(x) >= 2 else float(x.iloc[0]),
            ),
            cold_count=("t_total_ms", "count"),
        )
        .reset_index()
    )


def compute_error_metrics(df: pd.DataFrame) -> pd.DataFrame:
    grouped = (
        df.groupby(["config", "platform", "tier", "scenario"])
        .agg(
            total_requests=("status", "count"),
            errors=("status", lambda x: (x != 200).sum()),
            rate_limited=("upstream_rate_limited", "sum"),
        )
        .reset_index()
    )
    grouped["error_rate"] = grouped["errors"] / grouped["total_requests"].replace(0, np.nan)
    grouped["rate_limited_rate"] = grouped["rate_limited"] / grouped["total_requests"].replace(
        0, np.nan
    )
    grouped = grouped.fillna(0.0)
    return grouped


def compute_throughput_ceiling(df: pd.DataFrame) -> pd.DataFrame:
    """Max ramp rate where p99 < 2x sequential baseline and error_rate < 1%."""
    warm_success = df[
        (df["status"] == 200)
        & (df["cold"] == False)
        & (df["upstream_rate_limited"] == False)  # noqa: E712
    ]
    if warm_success.empty:
        return pd.DataFrame(columns=["platform", "tier", "max_req_s"])

    baseline = (
        warm_success[warm_success["scenario"] == "sequential"]
        .groupby(["platform", "tier"])["t_total_ms"]
        .quantile(0.99)
        .reset_index(name="baseline_p99")
    )

    ramp_all = df[df["scenario"] == "ramp"]
    if ramp_all.empty:
        return pd.DataFrame(columns=["platform", "tier", "max_req_s"])

    ramp_grouped = (
        ramp_all.groupby(["platform", "tier", "concurrency"])
        .agg(
            p99_ms=("t_total_ms", lambda x: np.percentile(x, 99)),
            total=("status", "count"),
            errors=("status", lambda x: (x != 200).sum()),
            rate_limited=("upstream_rate_limited", "sum"),
        )
        .reset_index()
    )
    ramp_grouped["error_rate"] = (ramp_grouped["errors"] - ramp_grouped["rate_limited"]).clip(
        lower=0
    ) / ramp_grouped["total"].replace(0, np.nan)
    ramp_grouped = ramp_grouped.fillna(0.0)

    merged = ramp_grouped.merge(baseline, on=["platform", "tier"], how="left")
    merged["pass"] = (merged["p99_ms"] < (2.0 * merged["baseline_p99"])) & (
        merged["error_rate"] < 0.01
    )

    ceilings = (
        merged[merged["pass"]]
        .groupby(["platform", "tier"])["concurrency"]
        .max()
        .reset_index(name="max_req_s")
    )
    return ceilings

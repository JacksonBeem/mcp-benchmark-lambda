"""
Compares hypothesis tier assignments to empirical measurements.
Run after Phase 2 (pilot benchmark).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, cast

import numpy as np
import orjson
import pandas as pd


def classify_empirical_tier(median_latency_ms: float, median_payload_bytes: int) -> str:
    """Classify a tool into a tier based on measured data."""
    if median_latency_ms < 100 and median_payload_bytes < 5_000:
        return "light"
    if median_latency_ms > 500 or median_payload_bytes > 100_000:
        return "heavy"
    return "medium"


def validate_tiers(pilot_data_dir: Path) -> pd.DataFrame:
    """
    Read pilot JSONL, compute per-tool metrics, classify empirically.
    Returns DataFrame with:
    server_name, tool_name, tier_hypothesis, tier_empirical, reclassified.
    """
    records: list[dict[str, Any]] = []
    for jsonl_file in pilot_data_dir.glob("*.jsonl"):
        for line in jsonl_file.read_bytes().split(b"\n"):
            if line.strip():
                records.append(cast(dict[str, Any], orjson.loads(line)))

    if not records:
        return pd.DataFrame(
            columns=[
                "server_name",
                "tool_name",
                "tier_hypothesis",
                "median_latency_ms",
                "p99_latency_ms",
                "median_payload_bytes",
                "sample_count",
                "tier_empirical",
                "reclassified",
            ]
        )

    df = pd.DataFrame(records)
    df = df[(df["status"] == 200) & (df["cold"] == False)]  # noqa: E712
    if df.empty:
        return pd.DataFrame(
            columns=[
                "server_name",
                "tool_name",
                "tier_hypothesis",
                "median_latency_ms",
                "p99_latency_ms",
                "median_payload_bytes",
                "sample_count",
                "tier_empirical",
                "reclassified",
            ]
        )

    grouped = (
        df.groupby(["server_name", "tool_name", "tier_hypothesis"])
        .agg(
            median_latency_ms=("t_total_ms", "median"),
            p99_latency_ms=("t_total_ms", lambda x: np.percentile(x, 99)),
            median_payload_bytes=("payload_bytes", "median"),
            sample_count=("t_total_ms", "count"),
        )
        .reset_index()
    )

    grouped["tier_empirical"] = grouped.apply(
        lambda row: classify_empirical_tier(
            median_latency_ms=float(row["median_latency_ms"]),
            median_payload_bytes=int(row["median_payload_bytes"]),
        ),
        axis=1,
    )
    grouped["reclassified"] = grouped["tier_hypothesis"] != grouped["tier_empirical"]
    return grouped

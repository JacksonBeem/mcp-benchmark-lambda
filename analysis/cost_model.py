"""
Lambda vs EC2 cost model and crossover solver.
"""

from __future__ import annotations

from typing import Callable

import pandas as pd

try:
    from scipy.optimize import brentq
except Exception:  # pragma: no cover - fallback if scipy is unavailable
    brentq = None

LAMBDA_PRICE_PER_GB_SECOND = 0.0000166667
LAMBDA_PRICE_PER_REQUEST = 0.0000002
EC2_HOURLY_RATES = {"t3.micro": 0.0104, "t3.small": 0.0208}


def lambda_cost_per_request(memory_mb: int, duration_ms: float) -> float:
    gb_seconds = (memory_mb / 1024.0) * (duration_ms / 1000.0)
    return gb_seconds * LAMBDA_PRICE_PER_GB_SECOND + LAMBDA_PRICE_PER_REQUEST


def lambda_hourly_cost(req_per_hour: float, memory_mb: int, avg_duration_ms: float) -> float:
    return req_per_hour * lambda_cost_per_request(memory_mb, avg_duration_ms)


def ec2_hourly_cost(instance_type: str) -> float:
    return EC2_HOURLY_RATES[instance_type]


def _fallback_bisection(
    fn: Callable[[float], float], lo: float, hi: float, steps: int = 100
) -> float:
    f_lo = fn(lo)
    f_hi = fn(hi)
    if f_lo == 0:
        return lo
    if f_hi == 0:
        return hi
    if f_lo * f_hi > 0:
        raise ValueError("Root is not bracketed.")
    for _ in range(steps):
        mid = (lo + hi) / 2.0
        f_mid = fn(mid)
        if abs(f_mid) < 1e-12:
            return mid
        if f_lo * f_mid <= 0:
            hi = mid
            f_hi = f_mid
        else:
            lo = mid
            f_lo = f_mid
    return (lo + hi) / 2.0


def find_crossover(memory_mb: int, avg_duration_ms: float, instance_type: str) -> float:
    """Solve lambda_hourly_cost(x) = ec2_hourly_cost for x in req/hr."""
    ec2_cost = ec2_hourly_cost(instance_type)

    def diff(x: float) -> float:
        return lambda_hourly_cost(x, memory_mb, avg_duration_ms) - ec2_cost

    try:
        if brentq is not None:
            return float(brentq(diff, 1, 10_000_000))
        return _fallback_bisection(diff, 1.0, 10_000_000.0)
    except ValueError:
        return float("inf")


def compute_crossovers(metrics_df: pd.DataFrame) -> list[dict[str, float | int | str]]:
    """Compute crossover for each tier x EC2 instance size."""
    results: list[dict[str, float | int | str]] = []
    memory_map = {"light": 256, "medium": 512, "heavy": 1024}

    for tier in ["light", "medium", "heavy"]:
        tier_data = metrics_df[
            (metrics_df["tier"] == tier)
            & (metrics_df["platform"] == "lambda")
            & (metrics_df["scenario"] == "sequential")
        ]
        if tier_data.empty:
            continue

        avg_duration = float(tier_data["t_total_ms"].mean())
        memory = memory_map[tier]

        for instance_type in ["t3.micro", "t3.small"]:
            crossover = find_crossover(memory, avg_duration, instance_type)
            results.append(
                {
                    "tier": tier,
                    "memory_mb": memory,
                    "avg_duration_ms": avg_duration,
                    "instance_type": instance_type,
                    "crossover_req_per_hour": crossover,
                    "lambda_cost_at_crossover": lambda_hourly_cost(crossover, memory, avg_duration),
                    "ec2_cost_per_hour": ec2_hourly_cost(instance_type),
                }
            )
    return results

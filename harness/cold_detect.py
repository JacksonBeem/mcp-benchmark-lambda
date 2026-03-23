from __future__ import annotations

from collections import defaultdict
from statistics import median


class ColdStartDetector:
    """
    Supplementary heuristic cold-start detector.

    Tracks warm latencies per (config, server_name) and flags outliers as possible cold starts.
    """

    def __init__(self, threshold_multiplier: float = 2.5, min_delta_ms: float = 100.0):
        self.threshold_multiplier = threshold_multiplier
        self.min_delta_ms = min_delta_ms
        self._warm_samples: dict[tuple[str, str], list[float]] = defaultdict(list)

    def is_cold(self, config: str, server_name: str, latency_ms: float) -> bool:
        key = (config, server_name)
        samples = self._warm_samples[key]

        if len(samples) < 5:
            samples.append(latency_ms)
            return False

        warm_baseline_ms = median(samples)
        cold = is_heuristic_cold_start(
            latency_ms=latency_ms,
            warm_baseline_ms=warm_baseline_ms,
            threshold_multiplier=self.threshold_multiplier,
            min_delta_ms=self.min_delta_ms,
        )
        if not cold:
            samples.append(latency_ms)
            if len(samples) > 200:
                del samples[: len(samples) - 200]
        return cold


def is_heuristic_cold_start(
    latency_ms: float,
    warm_baseline_ms: float,
    threshold_multiplier: float = 2.5,
    min_delta_ms: float = 100.0,
) -> bool:
    """
    Supplementary cold-start heuristic.

    A call is considered heuristically cold if it is both:
    - significantly above a known warm baseline (multiplier), and
    - at least `min_delta_ms` slower than that warm baseline.
    """

    if warm_baseline_ms <= 0:
        return False

    multiplier_hit = latency_ms >= warm_baseline_ms * threshold_multiplier
    delta_hit = (latency_ms - warm_baseline_ms) >= min_delta_ms
    return multiplier_hit and delta_hit

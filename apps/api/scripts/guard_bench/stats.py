"""Pure statistics and budget comparison. No app imports, so it is trivially testable."""
from __future__ import annotations

import math
import time
from typing import Callable

from . import constants as C


def percentile(sorted_values: list[float], pct: float) -> float:
    """Nearest-rank percentile of an already sorted list."""
    if not sorted_values:
        raise ValueError("no samples")
    rank = max(1, math.ceil(pct / 100.0 * len(sorted_values)))
    return sorted_values[rank - 1]


def summarize(samples_us: list[float]) -> dict:
    ordered = sorted(samples_us)
    mean = sum(ordered) / len(ordered)
    return {
        "samples": len(ordered),
        "p50_us": round(percentile(ordered, 50), 2),
        "p95_us": round(percentile(ordered, 95), 2),
        "p99_us": round(percentile(ordered, 99), 2),
        "mean_us": round(mean, 2),
        "decisions_per_sec": round(1_000_000.0 / mean, 1) if mean > 0 else 0.0,
    }


def best_round(rounds: list[dict]) -> dict:
    """The round with the lowest p95: the least disturbed measurement."""
    return min(rounds, key=lambda r: r["p95_us"])


def calibrate(iterations: int = 200_000) -> float:
    """Microseconds for a fixed pure-Python workload, to normalise machine speed."""
    best = float("inf")
    for _ in range(3):
        start = time.perf_counter_ns()
        acc = 0
        for i in range(iterations):
            acc += (i * 31) ^ (i >> 3)
        best = min(best, (time.perf_counter_ns() - start) / 1000.0)
    return round(best, 2)


def time_calls(fn: Callable[[], object], warmup: int, iterations: int) -> list[float]:
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(iterations):
        start = time.perf_counter_ns()
        fn()
        samples.append((time.perf_counter_ns() - start) / 1000.0)
    return samples


def check_budgets(current: dict, baseline: dict | None) -> list[str]:
    """Return human-readable violations; an empty list means the gate passes.

    A scenario fails when its p95 exceeds the absolute ceiling, or when its
    calibration-normalised p50 (the stable statistic on a shared machine) exceeds RELATIVE_P50_FACTOR times the baseline's
    by more than RELATIVE_NOISE_FLOOR_US. A scenario missing from the current
    run, or without a ceiling, also fails: silently dropping coverage must not
    pass the gate.
    """
    problems: list[str] = []
    scenarios = current.get("scenarios", {})
    for name in C.CEILINGS_P95_US:
        if name not in scenarios:
            problems.append(f"{name}: missing from the benchmark run")
    for name, result in scenarios.items():
        p95 = result["p95_us"]
        p50 = result["p50_us"]
        ceiling = C.CEILINGS_P95_US.get(name)
        if ceiling is None:
            problems.append(f"{name}: no absolute ceiling defined in constants.CEILINGS_P95_US")
        elif p95 > ceiling:
            problems.append(f"{name}: p95 {p95:.0f}us exceeds ceiling {ceiling:.0f}us")
        if baseline is None:
            continue
        base = baseline.get("scenarios", {}).get(name)
        if base is None:
            problems.append(f"{name}: not in the committed baseline; run with --update-baseline")
            continue
        cur_cal = current.get("calibration_us") or 1.0
        base_cal = baseline.get("calibration_us") or 1.0
        scaled_base = base["p50_us"] * (cur_cal / base_cal)
        allowed = scaled_base * C.RELATIVE_P50_FACTOR
        if p50 > allowed and (p50 - scaled_base) > C.RELATIVE_NOISE_FLOOR_US:
            problems.append(
                f"{name}: p50 {p50:.0f}us is {p50 / scaled_base:.1f}x the machine-adjusted "
                f"baseline {scaled_base:.0f}us (limit {C.RELATIVE_P50_FACTOR}x)"
            )
    return problems

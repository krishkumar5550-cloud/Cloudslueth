from __future__ import annotations

import math
import statistics
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.detection.config import MetricThresholdConfig

MAD_CONSISTENCY_CONSTANT = 0.6745


@dataclass(frozen=True)
class AnomalyPoint:
    """A single statistically anomalous observation with baseline context."""

    timestamp: datetime
    service_name: str
    metric_name: str
    metric_category: str
    baseline_median: float
    baseline_mad: float
    observed_value: float
    z_score: float
    pct_change: float
    explanation: str


def compute_median(values: list[float]) -> float:
    """Compute exact median of a non-empty list of floats."""
    if not values:
        raise ValueError("Cannot compute median of an empty list")
    return float(statistics.median(values))


def compute_mad(values: list[float], median_value: float) -> float:
    """Compute Median Absolute Deviation (MAD) around the given median."""
    if not values:
        raise ValueError("Cannot compute MAD of an empty list")
    deviations = [abs(v - median_value) for v in values]
    return compute_median(deviations)


def compute_pct_change(observed: float, baseline: float) -> float:
    """Compute percentage change relative to baseline with zero-baseline safety."""
    if abs(baseline) > 1e-9:
        return ((observed - baseline) / abs(baseline)) * 100.0
    if abs(observed) <= 1e-9:
        return 0.0
    return 100.0 if observed > 0 else -100.0


def compute_modified_z_score(
    observed: float,
    baseline_median: float,
    baseline_mad: float,
    mad_floor: float,
) -> float:
    """Compute MAD-based modified Z-score using a safe MAD floor."""
    scale = max(baseline_mad, mad_floor, 1e-9)
    return MAD_CONSISTENCY_CONSTANT * (observed - baseline_median) / scale


def _is_anomalous(
    observed: float,
    baseline_median: float,
    z_score: float,
    pct_change: float,
    cfg: MetricThresholdConfig,
) -> bool:
    if cfg.direction == "high":
        abs_delta = observed - baseline_median
        return (
            z_score >= cfg.z_threshold
            and abs_delta >= cfg.min_abs_delta
            and pct_change >= cfg.min_pct_change
        )
    # direction == "low"
    abs_delta = baseline_median - observed
    return (
        z_score <= -cfg.z_threshold
        and abs_delta >= cfg.min_abs_delta
        and pct_change <= -cfg.min_pct_change
    )


def _format_explanation(
    service_name: str,
    observed: float,
    baseline_median: float,
    baseline_mad: float,
    z_score: float,
    pct_change: float,
    cfg: MetricThresholdConfig,
) -> str:
    direction_word = "above" if cfg.direction == "high" else "below"
    return (
        f"{service_name} {cfg.metric_name} observed={observed:.2f} vs "
        f"historical median={baseline_median:.2f} (MAD={baseline_mad:.2f}), "
        f"{abs(pct_change):.1f}% {direction_word} baseline "
        f"(modified z={z_score:.2f}, threshold={cfg.z_threshold:.1f})."
    )


def detect_series_anomalies(
    service_name: str,
    series: list[tuple[datetime, float | None]],
    cfg: MetricThresholdConfig,
) -> list[AnomalyPoint]:
    """Detect persistent anomalies in a time series using strictly causal rolling baselines.

    - Never uses future points (baseline window is strictly [ts - lookback, ts)).
    - Handles missing/None/NaN values and irregular intervals via time-based lookback.
    - Applies persistence filtering (min_consecutive_points) to suppress single-bucket noise.
    """
    if not series:
        return []

    ordered = sorted(series, key=lambda item: item[0])
    lookback_delta = timedelta(hours=cfg.lookback_hours)
    max_gap_delta = timedelta(minutes=cfg.max_gap_minutes)

    window: deque[tuple[datetime, int, float]] = deque()
    tod_buckets: list[deque[float]] = [deque() for _ in range(24)]
    candidate_streak: list[AnomalyPoint] = []
    confirmed: list[AnomalyPoint] = []

    for ts, raw_val in ordered:
        # Evict points older than [ts - lookback, ts)
        cutoff = ts - lookback_delta
        while window and window[0][0] < cutoff:
            _, old_hour, _ = window.popleft()
            tod_buckets[old_hour].popleft()

        # Skip missing or non-finite values without poisoning the baseline
        if raw_val is None or not math.isfinite(raw_val):
            continue

        val = float(raw_val)
        hour = ts.hour

        # Only evaluate if we have enough strictly historical points
        if len(window) >= cfg.min_baseline_samples:
            # Stratify by time-of-day (+/- 1 hour) in O(1) bucket lookups
            prev_h = (hour - 1) % 24
            next_h = (hour + 1) % 24
            tod_len = len(tod_buckets[prev_h]) + len(tod_buckets[hour]) + len(tod_buckets[next_h])
            if tod_len >= cfg.min_baseline_samples:
                hist_values = [
                    *tod_buckets[prev_h],
                    *tod_buckets[hour],
                    *tod_buckets[next_h],
                ]
            else:
                hist_values = [v for _, _, v in window]
            med = compute_median(hist_values)
            mad = compute_mad(hist_values, med)
            z = compute_modified_z_score(val, med, mad, cfg.mad_floor)
            pct = compute_pct_change(val, med)

            if _is_anomalous(val, med, z, pct, cfg):
                point = AnomalyPoint(
                    timestamp=ts,
                    service_name=service_name,
                    metric_name=cfg.metric_name,
                    metric_category=cfg.metric_category,
                    baseline_median=round(med, 4),
                    baseline_mad=round(mad, 4),
                    observed_value=round(val, 4),
                    z_score=round(z, 3),
                    pct_change=round(pct, 2),
                    explanation=_format_explanation(
                        service_name, val, med, mad, z, pct, cfg
                    ),
                )
                if candidate_streak and (ts - candidate_streak[-1].timestamp) <= max_gap_delta:
                    candidate_streak.append(point)
                else:
                    if len(candidate_streak) >= cfg.min_consecutive_points:
                        confirmed.extend(candidate_streak)
                    candidate_streak = [point]
            else:
                if len(candidate_streak) >= cfg.min_consecutive_points:
                    confirmed.extend(candidate_streak)
                candidate_streak = []

        # Append current valid point AFTER evaluating it (strictly causal!)
        window.append((ts, hour, val))
        tod_buckets[hour].append(val)

    if len(candidate_streak) >= cfg.min_consecutive_points:
        confirmed.extend(candidate_streak)

    return confirmed

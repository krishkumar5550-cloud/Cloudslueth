from dataclasses import asdict, dataclass, field
from typing import Any, Literal


@dataclass(frozen=True)
class MetricThresholdConfig:
    """Threshold and baseline configuration for a specific metric."""

    metric_name: str
    metric_category: str
    direction: Literal["high", "low"] = "high"
    lookback_hours: float = 24.0
    min_baseline_samples: int = 8
    z_threshold: float = 3.5
    min_pct_change: float = 25.0
    min_abs_delta: float = 5.0
    mad_floor: float = 1.0
    min_consecutive_points: int = 2
    max_gap_minutes: float = 45.0

def default_metric_thresholds() -> dict[str, MetricThresholdConfig]:
    """Return calibrated metric-specific thresholds for infrastructure anomaly detection."""
    return {
        "cpu_utilization_pct": MetricThresholdConfig(
            metric_name="cpu_utilization_pct",
            metric_category="compute",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.0,
            min_pct_change=55.0,
            min_abs_delta=22.0,
            mad_floor=3.0,
            min_consecutive_points=3,
        ),
        "memory_utilization_pct": MetricThresholdConfig(
            metric_name="memory_utilization_pct",
            metric_category="compute",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.0,
            min_pct_change=25.0,
            min_abs_delta=14.0,
            mad_floor=2.0,
            min_consecutive_points=3,
        ),
        "cache_hit_rate_pct": MetricThresholdConfig(
            metric_name="cache_hit_rate_pct",
            metric_category="cache",
            direction="low",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.0,
            min_pct_change=35.0,
            min_abs_delta=25.0,
            mad_floor=2.5,
            min_consecutive_points=2,
        ),
        "queue_depth": MetricThresholdConfig(
            metric_name="queue_depth",
            metric_category="background_job",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.5,
            min_pct_change=150.0,
            min_abs_delta=50.0,
            mad_floor=3.0,
            min_consecutive_points=3,
        ),
        "api_request_volume": MetricThresholdConfig(
            metric_name="api_request_volume",
            metric_category="api_traffic",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.5,
            min_pct_change=120.0,
            min_abs_delta=500.0,
            mad_floor=50.0,
            min_consecutive_points=3,
        ),
        "api_latency_ms": MetricThresholdConfig(
            metric_name="api_latency_ms",
            metric_category="api_latency",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.0,
            min_pct_change=80.0,
            min_abs_delta=35.0,
            mad_floor=4.0,
            min_consecutive_points=3,
        ),
        "api_error_rate": MetricThresholdConfig(
            metric_name="api_error_rate",
            metric_category="error_rate",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=3.5,
            min_pct_change=0.0,
            min_abs_delta=0.06,
            mad_floor=0.015,
            min_consecutive_points=2,
        ),
        "api_retry_rate": MetricThresholdConfig(
            metric_name="api_retry_rate",
            metric_category="retry_rate",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=3.5,
            min_pct_change=0.0,
            min_abs_delta=0.12,
            mad_floor=0.015,
            min_consecutive_points=2,
        ),
        "db_query_executions": MetricThresholdConfig(
            metric_name="db_query_executions",
            metric_category="database",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.5,
            min_pct_change=120.0,
            min_abs_delta=400.0,
            mad_floor=40.0,
            min_consecutive_points=3,
        ),
        "db_query_duration_ms": MetricThresholdConfig(
            metric_name="db_query_duration_ms",
            metric_category="database",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=12,
            z_threshold=4.0,
            min_pct_change=80.0,
            min_abs_delta=8.0,
            mad_floor=1.5,
            min_consecutive_points=3,
        ),
        "hourly_cost_usd": MetricThresholdConfig(
            metric_name="hourly_cost_usd",
            metric_category="cost",
            direction="high",
            lookback_hours=168.0,
            min_baseline_samples=6,
            z_threshold=4.0,
            min_pct_change=50.0,
            min_abs_delta=0.08,
            mad_floor=0.03,
            min_consecutive_points=2,
            max_gap_minutes=120.0,
        ),
    }

@dataclass(frozen=True)
class DetectionConfig:
    """Top-level configuration for the statistical anomaly detection engine."""

    correlation_window_minutes: float = 60.0
    duplicate_cooldown_minutes: float = 120.0
    replace_existing: bool = True
    thresholds: dict[str, MetricThresholdConfig] = field(default_factory=default_metric_thresholds)

    def to_dict(self) -> dict[str, Any]:
        return {
            "correlation_window_minutes": self.correlation_window_minutes,
            "duplicate_cooldown_minutes": self.duplicate_cooldown_minutes,
            "replace_existing": self.replace_existing,
            "thresholds": {k: asdict(v) for k, v in self.thresholds.items()},
        }

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from enum import StrEnum


class ScenarioType(StrEnum):
    MISSING_CACHE_CONFIG = "missing_cache_config"
    EXCESSIVE_RETRY_BEHAVIOR = "excessive_retry_behavior"
    RUNAWAY_BACKGROUND_JOB = "runaway_background_job"
    GRADUAL_MEMORY_GROWTH = "gradual_memory_growth"
    ABNORMAL_INCOMING_TRAFFIC = "abnormal_incoming_traffic"


@dataclass(frozen=True)
class PricingAssumptions:
    """Explicit cloud pricing rates (USD) used to derive CloudCostRecord rows."""

    compute_vcpu_per_hour_usd: float = 0.048
    compute_memory_gb_per_hour_usd: float = 0.0065
    postgres_instance_per_hour_usd: float = 0.34
    postgres_iops_per_10k_usd: float = 0.0025
    storage_gb_per_hour_usd: float = 0.00014
    network_egress_per_gb_usd: float = 0.09
    background_job_unit_usd: float = 0.012

    def to_dict(self) -> dict[str, float]:
        return asdict(self)


@dataclass(frozen=True)
class IncidentConfig:
    """Configuration for a single injected incident scenario."""

    scenario_type: ScenarioType
    start_offset_hours: float
    duration_hours: float
    affected_service: str | None = None
    severity: str = "high"
    intensity: float = 1.0

    def __post_init__(self) -> None:
        if self.start_offset_hours < 0:
            raise ValueError("start_offset_hours must be >= 0")
        if self.duration_hours <= 0:
            raise ValueError("duration_hours must be > 0")
        if self.intensity <= 0:
            raise ValueError("intensity must be > 0")


DEFAULT_SIMULATION_START = datetime(2026, 11, 1, 0, 0, 0, tzinfo=timezone.utc)


def default_incident_suite() -> list[IncidentConfig]:
    """Return a non-overlapping 14-day schedule covering all 5 incident scenarios."""
    return [
        IncidentConfig(
            scenario_type=ScenarioType.MISSING_CACHE_CONFIG,
            start_offset_hours=36.0,
            duration_hours=10.0,
            affected_service="catalog-api",
            severity="high",
            intensity=1.0,
        ),
        IncidentConfig(
            scenario_type=ScenarioType.EXCESSIVE_RETRY_BEHAVIOR,
            start_offset_hours=96.0,
            duration_hours=8.0,
            affected_service="orders-api",
            severity="high",
            intensity=1.0,
        ),
        IncidentConfig(
            scenario_type=ScenarioType.RUNAWAY_BACKGROUND_JOB,
            start_offset_hours=150.0,
            duration_hours=12.0,
            affected_service="billing-reconciler",
            severity="critical",
            intensity=1.0,
        ),
        IncidentConfig(
            scenario_type=ScenarioType.GRADUAL_MEMORY_GROWTH,
            start_offset_hours=192.0,
            duration_hours=48.0,
            affected_service="checkout-api",
            severity="high",
            intensity=1.0,
        ),
        IncidentConfig(
            scenario_type=ScenarioType.ABNORMAL_INCOMING_TRAFFIC,
            start_offset_hours=276.0,
            duration_hours=9.0,
            affected_service="api-gateway",
            severity="critical",
            intensity=1.0,
        ),
    ]


@dataclass(frozen=True)
class SimulationConfig:
    """Top-level configuration for a synthetic 14-day infrastructure simulation run."""

    name: str = "default-14d-simulation"
    seed: int = 42
    days: int = 14
    interval_minutes: int = 15
    start_time: datetime = DEFAULT_SIMULATION_START
    is_control: bool = False
    incidents: tuple[IncidentConfig, ...] = field(default_factory=tuple)
    pricing: PricingAssumptions = field(default_factory=PricingAssumptions)

    def __post_init__(self) -> None:
        if self.days <= 0:
            raise ValueError("days must be > 0")
        if self.interval_minutes <= 0 or 60 % self.interval_minutes != 0:
            raise ValueError("interval_minutes must be a positive divisor of 60")
        if self.start_time.tzinfo is None:
            raise ValueError("start_time must be timezone-aware (UTC)")
        if self.is_control and len(self.incidents) > 0:
            raise ValueError("control datasets cannot contain injected incidents")
        total_hours = self.days * 24.0
        for inc in self.incidents:
            if inc.start_offset_hours >= total_hours:
                raise ValueError(
                    f"incident {inc.scenario_type.value} start_offset_hours ({inc.start_offset_hours}) "
                    f"must be less than total simulation hours ({total_hours})"
                )

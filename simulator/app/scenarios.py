from dataclasses import dataclass
from datetime import datetime, timedelta

from app.config import IncidentConfig, ScenarioType


@dataclass(frozen=True)
class ResolvedIncident:
    """An IncidentConfig resolved to concrete UTC start/end timestamps."""

    config: IncidentConfig
    affected_service: str
    start_time: datetime
    end_time: datetime
    trigger_commit_sha: str | None
    root_cause_summary: str

    def is_active(self, ts: datetime) -> bool:
        return self.start_time <= ts < self.end_time

    def progress(self, ts: datetime) -> float:
        """Return normalized progress in [0.0, 1.0] within the incident window."""
        total = (self.end_time - self.start_time).total_seconds()
        if total <= 0:
            return 0.0
        elapsed = (ts - self.start_time).total_seconds()
        return max(0.0, min(1.0, elapsed / total))


DEFAULT_SERVICE_FOR_SCENARIO: dict[ScenarioType, str] = {
    ScenarioType.MISSING_CACHE_CONFIG: "catalog-api",
    ScenarioType.EXCESSIVE_RETRY_BEHAVIOR: "orders-api",
    ScenarioType.RUNAWAY_BACKGROUND_JOB: "billing-reconciler",
    ScenarioType.GRADUAL_MEMORY_GROWTH: "checkout-api",
    ScenarioType.ABNORMAL_INCOMING_TRAFFIC: "api-gateway",
}

# Realistic, non-leaky commit messages for code/config-triggered scenarios.
SCENARIO_COMMIT_TEMPLATES: dict[ScenarioType, tuple[str, str]] = {
    ScenarioType.MISSING_CACHE_CONFIG: (
        "refactor(catalog): simplify environment config loader for cache client",
        "Disabled Redis cache lookup in catalog-api due to missing CACHE_TTL/CACHE_ENABLED config key after config refactor.",
    ),
    ScenarioType.EXCESSIVE_RETRY_BEHAVIOR: (
        "feat(orders): add automatic upstream retry wrapper for payment client",
        "Aggressive unjittered retry loop in orders-api multiplied upstream request volume and tail latency.",
    ),
    ScenarioType.RUNAWAY_BACKGROUND_JOB: (
        "perf(billing): update batch cursor pagination in reconciliation worker",
        "Pagination cursor bug in billing-reconciler caused repeated full-table scans and runaway worker CPU/IOPS.",
    ),
    ScenarioType.GRADUAL_MEMORY_GROWTH: (
        "feat(checkout): cache session pricing rules in worker process",
        "Unbounded in-memory dictionary in checkout-api retained per-session objects, causing gradual memory growth.",
    ),
    ScenarioType.ABNORMAL_INCOMING_TRAFFIC: (
        "",
        "External unauthenticated burst traffic targeted public search/catalog endpoints on api-gateway.",
    ),
}


UNRELATED_COMMIT_POOL: list[tuple[str, str]] = [
    ("api-gateway", "chore(gateway): update TLS cipher suite order"),
    ("api-gateway", "fix(gateway): normalize trailing slash on health route"),
    ("api-gateway", "docs(gateway): document rate-limit response headers"),
    ("orders-api", "test(orders): add unit tests for order status transitions"),
    ("orders-api", "refactor(orders): extract currency rounding helper"),
    ("orders-api", "chore(orders): bump pydantic dependency to patch release"),
    ("catalog-api", "fix(catalog): handle empty category filter cleanly"),
    ("catalog-api", "chore(catalog): add structured log fields for SKU lookup"),
    ("catalog-api", "test(catalog): cover pagination boundary cases"),
    ("checkout-api", "refactor(checkout): rename tax calculation intermediate"),
    ("checkout-api", "docs(checkout): clarify idempotency key header usage"),
    ("checkout-api", "fix(checkout): trim whitespace on postal code input"),
    ("billing-reconciler", "chore(billing): add daily summary log line"),
    ("billing-reconciler", "test(billing): add fixture for zero-dollar invoice"),
    ("log-compactor", "chore(compactor): rotate archive manifest naming"),
    ("log-compactor", "fix(compactor): skip empty partition directories"),
]

AUTHORS: tuple[str, ...] = (
    "alice.chen",
    "marcus.patel",
    "priya.nair",
    "david.kim",
    "elena.rostova",
    "omar.hassan",
)


def resolve_incidents(
    simulation_start: datetime,
    incidents: tuple[IncidentConfig, ...],
    commit_shas: list[str | None],
) -> list[ResolvedIncident]:
    """Resolve IncidentConfig items into concrete time-bounded ResolvedIncident objects."""
    resolved: list[ResolvedIncident] = []
    for idx, cfg in enumerate(incidents):
        service = cfg.affected_service or DEFAULT_SERVICE_FOR_SCENARIO[cfg.scenario_type]
        start_ts = simulation_start + timedelta(hours=cfg.start_offset_hours)
        end_ts = start_ts + timedelta(hours=cfg.duration_hours)
        _, summary = SCENARIO_COMMIT_TEMPLATES[cfg.scenario_type]
        resolved.append(
            ResolvedIncident(
                config=cfg,
                affected_service=service,
                start_time=start_ts,
                end_time=end_ts,
                trigger_commit_sha=commit_shas[idx],
                root_cause_summary=summary,
            )
        )
    return resolved

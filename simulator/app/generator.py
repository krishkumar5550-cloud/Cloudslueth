from __future__ import annotations

import logging
import random
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import PricingAssumptions, ScenarioType, SimulationConfig
from app.db_bridge import ensure_backend_on_path
from app.patterns import (
    daily_traffic_multiplier,
    deterministic_hex,
    deterministic_uuid,
    nightly_batch_multiplier,
)
from app.scenarios import (
    AUTHORS,
    DEFAULT_SERVICE_FOR_SCENARIO,
    SCENARIO_COMMIT_TEMPLATES,
    UNRELATED_COMMIT_POOL,
    ResolvedIncident,
    resolve_incidents,
)

ensure_backend_on_path()

from app.db.models import (  # noqa: E402
    ApiRequestLog,
    CloudCostRecord,
    DatabaseQueryActivity,
    DeploymentRecord,
    DeveloperCommit,
    GroundTruthIncident,
    InfrastructureMetric,
    SimulationRun,
)

logger = logging.getLogger(__name__)


@dataclass
class ResourceSpec:
    service_name: str
    resource_type: str
    base_cpu: float
    base_mem_pct: float
    total_mem_mb: float
    base_iops: float
    base_storage_gb: float
    base_net_in_mb: float
    base_net_out_mb: float
    base_instances: int
    vcpu_per_instance: float
    has_cache: bool = False


RESOURCES: tuple[ResourceSpec, ...] = (
    ResourceSpec("api-gateway", "api_service", 22.0, 42.0, 4096.0, 120.0, 20.0, 180.0, 240.0, 2, 2.0, False),
    ResourceSpec("catalog-api", "api_service", 26.0, 48.0, 4096.0, 90.0, 15.0, 95.0, 140.0, 2, 2.0, True),
    ResourceSpec("orders-api", "api_service", 24.0, 46.0, 4096.0, 110.0, 18.0, 85.0, 110.0, 2, 2.0, True),
    ResourceSpec("checkout-api", "api_service", 20.0, 44.0, 4096.0, 80.0, 16.0, 70.0, 90.0, 2, 2.0, False),
    ResourceSpec("postgres-primary", "database", 30.0, 62.0, 16384.0, 950.0, 420.0, 160.0, 210.0, 1, 8.0, True),
    ResourceSpec("compute-api-pool", "compute", 28.0, 52.0, 32768.0, 220.0, 120.0, 260.0, 310.0, 4, 4.0, False),
    ResourceSpec("compute-worker-pool", "compute", 25.0, 45.0, 16384.0, 310.0, 160.0, 90.0, 80.0, 2, 4.0, False),
    ResourceSpec("object-storage", "storage", 4.0, 12.0, 2048.0, 450.0, 1850.0, 140.0, 220.0, 1, 1.0, False),
    ResourceSpec("block-storage", "storage", 6.0, 15.0, 2048.0, 620.0, 640.0, 110.0, 115.0, 1, 1.0, False),
    ResourceSpec("billing-reconciler", "background_job", 18.0, 38.0, 4096.0, 240.0, 35.0, 45.0, 30.0, 1, 2.0, False),
    ResourceSpec("log-compactor", "background_job", 15.0, 34.0, 4096.0, 380.0, 80.0, 65.0, 40.0, 1, 2.0, False),
)


API_ENDPOINTS: dict[str, tuple[tuple[str, str], ...]] = {
    "api-gateway": (("GET", "/api/v1/search"), ("GET", "/api/v1/catalog"), ("POST", "/api/v1/orders")),
    "catalog-api": (("GET", "/internal/catalog/items"), ("GET", "/internal/catalog/categories")),
    "orders-api": (("POST", "/internal/orders"), ("GET", "/internal/orders/status")),
    "checkout-api": (("POST", "/internal/checkout/session"), ("POST", "/internal/checkout/confirm")),
}


QUERY_FINGERPRINTS: tuple[tuple[str, str, str, float, int], ...] = (
    ("catalog-api", "SELECT * FROM products WHERE category_id = $1 LIMIT 50", "SELECT", 2.4, 180),
    ("catalog-api", "SELECT id, price, stock FROM sku_inventory WHERE product_id = $1", "SELECT", 1.8, 45),
    ("orders-api", "INSERT INTO orders (id, user_id, total_cents, status) VALUES ($1, $2, $3, $4)", "INSERT", 4.1, 1),
    ("orders-api", "SELECT * FROM orders WHERE user_id = $1 ORDER BY created_at DESC LIMIT 20", "SELECT", 3.5, 65),
    ("checkout-api", "UPDATE checkout_sessions SET state = $1 WHERE id = $2", "UPDATE", 3.2, 1),
    ("billing-reconciler", "SELECT id, amount_cents FROM ledger_entries WHERE settled = false LIMIT 1000", "SELECT", 18.5, 12000),
)


@dataclass
class GeneratedDataset:
    run_id: uuid.UUID
    run_metadata: dict[str, Any]
    infrastructure_metrics: list[dict[str, Any]]
    api_request_logs: list[dict[str, Any]]
    database_query_activity: list[dict[str, Any]]
    cloud_cost_records: list[dict[str, Any]]
    developer_commits: list[dict[str, Any]]
    deployment_records: list[dict[str, Any]]
    ground_truth_incidents: list[dict[str, Any]]


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _generate_commits_and_deployments(
    rng: random.Random,
    run_id: uuid.UUID,
    config: SimulationConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[ResolvedIncident]]:
    """Generate realistic unrelated commits/deployments plus incident-triggering commits."""
    end_time = config.start_time + timedelta(days=config.days)
    total_hours = config.days * 24

    commits: list[dict[str, Any]] = []
    deployments: list[dict[str, Any]] = []

    # Generate ~4-5 unrelated commits per day (56-70 commits over 14 days)
    unrelated_count = max(8, int(config.days * 4.5))
    for i in range(unrelated_count):
        offset_hours = rng.uniform(0.5, max(1.0, total_hours - 0.5))
        committed_at = config.start_time + timedelta(hours=offset_hours)
        service_name, message = rng.choice(UNRELATED_COMMIT_POOL)
        author = rng.choice(AUTHORS)
        sha = deterministic_hex(rng, 40)
        commits.append(
            {
                "simulation_run_id": run_id,
                "commit_sha": sha,
                "service_name": service_name,
                "author": author,
                "message": message,
                "files_changed": rng.randint(1, 6),
                "lines_added": rng.randint(4, 120),
                "lines_deleted": rng.randint(1, 60),
                "committed_at": committed_at,
            }
        )
        # Deploy roughly 35% of routine commits
        if rng.random() < 0.35:
            deployed_at = min(end_time - timedelta(minutes=1), committed_at + timedelta(minutes=rng.randint(8, 35)))
            deployments.append(
                {
                    "simulation_run_id": run_id,
                    "deployment_id": f"dep-{deterministic_hex(rng, 12)}",
                    "service_name": service_name,
                    "version": f"v1.{10 + (i // 3)}.{i % 10}",
                    "commit_sha": sha,
                    "deployed_by": author,
                    "environment": "production",
                    "status": "succeeded",
                    "deployed_at": deployed_at,
                }
            )

    # Generate trigger commits & deployments for code/config-based incidents
    trigger_shas: list[str | None] = []
    for idx, inc in enumerate(config.incidents):
        commit_msg, _ = SCENARIO_COMMIT_TEMPLATES[inc.scenario_type]
        if not commit_msg:
            trigger_shas.append(None)
            continue

        service_name = inc.affected_service or DEFAULT_SERVICE_FOR_SCENARIO[inc.scenario_type]
        inc_start = config.start_time + timedelta(hours=inc.start_offset_hours)
        deploy_time = max(config.start_time, inc_start - timedelta(minutes=rng.randint(5, 18)))
        commit_time = max(config.start_time, deploy_time - timedelta(minutes=rng.randint(10, 30)))
        author = rng.choice(AUTHORS)
        sha = deterministic_hex(rng, 40)
        trigger_shas.append(sha)

        commits.append(
            {
                "simulation_run_id": run_id,
                "commit_sha": sha,
                "service_name": service_name,
                "author": author,
                "message": commit_msg,
                "files_changed": rng.randint(2, 5),
                "lines_added": rng.randint(15, 85),
                "lines_deleted": rng.randint(5, 40),
                "committed_at": commit_time,
            }
        )
        deployments.append(
            {
                "simulation_run_id": run_id,
                "deployment_id": f"dep-{deterministic_hex(rng, 12)}",
                "service_name": service_name,
                "version": f"v1.{20 + idx}.{rng.randint(0, 9)}",
                "commit_sha": sha,
                "deployed_by": author,
                "environment": "production",
                "status": "succeeded",
                "deployed_at": deploy_time,
            }
        )

    commits.sort(key=lambda c: c["committed_at"])
    deployments.sort(key=lambda d: d["deployed_at"])
    resolved = resolve_incidents(config.start_time, config.incidents, trigger_shas)
    return commits, deployments, resolved


def _compute_hourly_costs(
    run_id: uuid.UUID,
    hour_ts: datetime,
    hourly_accumulators: dict[str, dict[str, float]],
    pricing: PricingAssumptions,
) -> list[dict[str, Any]]:
    """Derive explicit hourly CloudCostRecord rows from accumulated resource usage."""
    records: list[dict[str, Any]] = []

    def add_record(category: str, service: str, unit: str, qty: float, rate: float) -> None:
        qty_rounded = round(qty, 4)
        unit_dec = Decimal(str(rate)).quantize(Decimal("0.000001"))
        cost_dec = (Decimal(str(qty_rounded)) * unit_dec).quantize(Decimal("0.000001"))
        records.append(
            {
                "simulation_run_id": run_id,
                "timestamp": hour_ts,
                "service_category": category,
                "service_name": service,
                "usage_unit": unit,
                "usage_quantity": qty_rounded,
                "unit_price_usd": unit_dec,
                "cost_usd": cost_dec,
            }
        )

    for service_name, acc in hourly_accumulators.items():
        buckets = max(1.0, acc["buckets"])
        avg_vcpu_hours = acc["vcpu_hours_sum"] / buckets
        avg_mem_gb_hours = acc["mem_gb_hours_sum"] / buckets
        avg_storage_gb = acc["storage_gb_sum"] / buckets
        total_egress_gb = acc["net_out_mb_sum"] / 1024.0
        avg_iops = acc["iops_sum"] / buckets

        if acc["resource_type"] in ("api_service", "compute"):
            add_record("compute", service_name, "vcpu_hour", avg_vcpu_hours, pricing.compute_vcpu_per_hour_usd)
            add_record("compute_memory", service_name, "gb_hour", avg_mem_gb_hours, pricing.compute_memory_gb_per_hour_usd)
            add_record("network", service_name, "egress_gb", total_egress_gb, pricing.network_egress_per_gb_usd)
        elif acc["resource_type"] == "database":
            add_record("database", service_name, "instance_hour", 1.0, pricing.postgres_instance_per_hour_usd)
            add_record("database_iops", service_name, "10k_iops_hour", avg_iops / 10000.0, pricing.postgres_iops_per_10k_usd)
            add_record("storage", service_name, "gb_hour", avg_storage_gb, pricing.storage_gb_per_hour_usd)
        elif acc["resource_type"] == "storage":
            add_record("storage", service_name, "gb_hour", avg_storage_gb, pricing.storage_gb_per_hour_usd)
            add_record("network", service_name, "egress_gb", total_egress_gb, pricing.network_egress_per_gb_usd)
        elif acc["resource_type"] == "background_job":
            job_units = max(1.0, acc["cpu_pct_sum"] / buckets / 10.0)
            add_record("background_jobs", service_name, "job_execution_unit", job_units, pricing.background_job_unit_usd)
            add_record("compute_memory", service_name, "gb_hour", avg_mem_gb_hours, pricing.compute_memory_gb_per_hour_usd)

    return records


def generate_dataset(config: SimulationConfig) -> GeneratedDataset:
    """Generate a complete, reproducible synthetic infrastructure dataset."""
    rng = random.Random(config.seed)
    run_id = deterministic_uuid(rng)
    end_time = config.start_time + timedelta(days=config.days)

    commits, deployments, resolved_incidents = _generate_commits_and_deployments(rng, run_id, config)

    infra_rows: list[dict[str, Any]] = []
    api_rows: list[dict[str, Any]] = []
    db_rows: list[dict[str, Any]] = []
    cost_rows: list[dict[str, Any]] = []

    total_minutes = config.days * 24 * 60
    num_buckets = total_minutes // config.interval_minutes
    buckets_per_hour = 60 // config.interval_minutes

    hourly_acc: dict[str, dict[str, float]] = {}

    for bucket_idx in range(num_buckets):
        ts = config.start_time + timedelta(minutes=bucket_idx * config.interval_minutes)
        traffic_mult = daily_traffic_multiplier(ts)
        batch_mult = nightly_batch_multiplier(ts)
        day_fraction = (ts - config.start_time).total_seconds() / 86400.0

        # Active incidents in this bucket
        active_by_type: dict[ScenarioType, ResolvedIncident] = {
            inc.config.scenario_type: inc for inc in resolved_incidents if inc.is_active(ts)
        }

        # Precompute scenario intensities
        missing_cache_inc = active_by_type.get(ScenarioType.MISSING_CACHE_CONFIG)
        retry_inc = active_by_type.get(ScenarioType.EXCESSIVE_RETRY_BEHAVIOR)
        runaway_inc = active_by_type.get(ScenarioType.RUNAWAY_BACKGROUND_JOB)
        mem_leak_inc = active_by_type.get(ScenarioType.GRADUAL_MEMORY_GROWTH)
        traffic_inc = active_by_type.get(ScenarioType.ABNORMAL_INCOMING_TRAFFIC)

        # 1. Infrastructure metrics
        for spec in RESOURCES:
            noise = rng.uniform(0.94, 1.06)
            load_mult = batch_mult if spec.resource_type == "background_job" else traffic_mult

            cpu = spec.base_cpu * load_mult * noise
            mem_pct = spec.base_mem_pct * (0.85 + 0.15 * load_mult) * rng.uniform(0.97, 1.03)
            iops = spec.base_iops * load_mult * noise
            storage_gb = spec.base_storage_gb + (day_fraction * (2.5 if spec.resource_type == "storage" else 0.4))
            net_in = spec.base_net_in_mb * load_mult * noise
            net_out = spec.base_net_out_mb * load_mult * noise
            instances = spec.base_instances
            queue_depth = int(max(0, round(3 * load_mult * rng.uniform(0.7, 1.3)))) if spec.resource_type == "background_job" else 0
            cache_hit = round(_clamp(92.5 * rng.uniform(0.97, 1.02), 80.0, 99.5), 2) if spec.has_cache else None

            # Apply incident effects to metrics
            if missing_cache_inc:
                intensity = missing_cache_inc.config.intensity
                if spec.service_name == missing_cache_inc.affected_service:
                    cache_hit = round(_clamp(4.5 / intensity, 0.5, 15.0), 2)
                    cpu *= 1.35 * intensity
                elif spec.service_name == "postgres-primary":
                    cpu = _clamp(cpu * (2.2 * intensity), 0.0, 98.5)
                    iops *= 2.8 * intensity
                    mem_pct = _clamp(mem_pct * 1.18, 0.0, 96.0)

            if retry_inc:
                intensity = retry_inc.config.intensity
                if spec.service_name == retry_inc.affected_service:
                    cpu = _clamp(cpu * (2.6 * intensity), 0.0, 98.0)
                    net_out *= 3.4 * intensity
                    net_in *= 2.8 * intensity
                    instances = max(instances, int(spec.base_instances * 1.5))
                elif spec.service_name == "compute-api-pool":
                    cpu = _clamp(cpu * 1.45, 0.0, 97.0)

            if runaway_inc:
                intensity = runaway_inc.config.intensity
                if spec.service_name == runaway_inc.affected_service:
                    cpu = _clamp(94.0 + rng.uniform(-2.0, 5.0), 85.0, 99.8)
                    iops *= 4.5 * intensity
                    storage_gb += 18.0 * intensity
                    queue_depth += int(240 * intensity)
                elif spec.service_name == "compute-worker-pool":
                    cpu = _clamp(cpu * 2.4, 0.0, 98.0)
                elif spec.service_name == "postgres-primary":
                    cpu = _clamp(cpu * 1.55, 0.0, 98.0)
                    iops *= 1.9

            if mem_leak_inc and spec.service_name == mem_leak_inc.affected_service:
                prog = mem_leak_inc.progress(ts)
                leak_boost = 48.0 * prog * mem_leak_inc.config.intensity
                mem_pct = _clamp(spec.base_mem_pct + leak_boost + rng.uniform(-0.6, 0.6), 0.0, 98.5)
                if prog > 0.75:
                    cpu = _clamp(cpu * 1.35, 0.0, 96.0)  # GC thrashing

            if traffic_inc:
                intensity = traffic_inc.config.intensity
                if spec.service_name == traffic_inc.affected_service:
                    cpu = _clamp(cpu * (3.1 * intensity), 0.0, 99.0)
                    net_in *= 5.2 * intensity
                    net_out *= 4.6 * intensity
                    instances = spec.base_instances + int(3 * intensity)
                elif spec.service_name == "compute-api-pool":
                    cpu = _clamp(cpu * 1.85, 0.0, 98.0)
                    instances = spec.base_instances + 2

            cpu = round(_clamp(cpu, 1.0, 99.9), 2)
            mem_pct = round(_clamp(mem_pct, 5.0, 99.5), 2)
            mem_used_mb = round((mem_pct / 100.0) * spec.total_mem_mb * instances, 2)
            iops = round(max(1.0, iops), 2)
            storage_gb = round(storage_gb, 2)
            net_in = round(max(0.1, net_in), 2)
            net_out = round(max(0.1, net_out), 2)

            infra_rows.append(
                {
                    "simulation_run_id": run_id,
                    "timestamp": ts,
                    "service_name": spec.service_name,
                    "resource_type": spec.resource_type,
                    "cpu_utilization_pct": cpu,
                    "memory_utilization_pct": mem_pct,
                    "memory_used_mb": mem_used_mb,
                    "disk_iops": iops,
                    "storage_used_gb": storage_gb,
                    "network_in_mb": net_in,
                    "network_out_mb": net_out,
                    "active_instances": instances,
                    "queue_depth": queue_depth,
                    "cache_hit_rate_pct": cache_hit,
                }
            )

            acc = hourly_acc.setdefault(
                spec.service_name,
                {
                    "resource_type": spec.resource_type,
                    "buckets": 0.0,
                    "vcpu_hours_sum": 0.0,
                    "mem_gb_hours_sum": 0.0,
                    "storage_gb_sum": 0.0,
                    "net_out_mb_sum": 0.0,
                    "iops_sum": 0.0,
                    "cpu_pct_sum": 0.0,
                },
            )
            acc["buckets"] += 1.0
            acc["vcpu_hours_sum"] += instances * spec.vcpu_per_instance
            acc["mem_gb_hours_sum"] += mem_used_mb / 1024.0
            acc["storage_gb_sum"] += storage_gb
            acc["net_out_mb_sum"] += net_out
            acc["iops_sum"] += iops
            acc["cpu_pct_sum"] += cpu

        # 2. API request logs
        for service_name, endpoints in API_ENDPOINTS.items():
            for method, endpoint in endpoints:
                base_reqs = int(round(180 * traffic_mult * rng.uniform(0.88, 1.12)))
                latency = rng.uniform(18.0, 42.0) * (0.9 + 0.1 * traffic_mult)
                status_code = 200
                retries = 0
                client_type = "web" if service_name == "api-gateway" else "internal"

                if missing_cache_inc and service_name == missing_cache_inc.affected_service:
                    latency *= 3.8 * missing_cache_inc.config.intensity
                    if rng.random() < 0.08:
                        status_code = 504

                if retry_inc and service_name == retry_inc.affected_service:
                    intensity = retry_inc.config.intensity
                    base_reqs = int(base_reqs * (3.2 * intensity))
                    retries = int(base_reqs * 0.65)
                    latency *= 2.9 * intensity
                    if rng.random() < 0.35:
                        status_code = rng.choice([502, 503, 504])

                if mem_leak_inc and service_name == mem_leak_inc.affected_service:
                    prog = mem_leak_inc.progress(ts)
                    latency *= 1.0 + 1.8 * prog
                    if prog > 0.8 and rng.random() < 0.2:
                        status_code = 503

                if traffic_inc and service_name == traffic_inc.affected_service:
                    intensity = traffic_inc.config.intensity
                    base_reqs = int(base_reqs * (5.5 * intensity))
                    latency *= 2.4 * intensity
                    client_type = "external_burst"
                    if rng.random() < 0.3:
                        status_code = rng.choice([429, 503])

                api_rows.append(
                    {
                        "simulation_run_id": run_id,
                        "timestamp": ts,
                        "service_name": service_name,
                        "endpoint": endpoint,
                        "http_method": method,
                        "status_code": status_code,
                        "request_count": max(1, base_reqs),
                        "latency_ms": round(latency, 2),
                        "retry_count": retries,
                        "client_type": client_type,
                        "trace_id": deterministic_hex(rng, 24),
                    }
                )

        # 3. Database query activity
        for caller_svc, fingerprint, qtype, base_mean_ms, base_rows_per_exec in QUERY_FINGERPRINTS:
            load = batch_mult if caller_svc == "billing-reconciler" else traffic_mult
            exec_count = max(1, int(round(120 * load * rng.uniform(0.9, 1.1))))
            mean_ms = base_mean_ms * rng.uniform(0.9, 1.15)
            rows_scanned = exec_count * base_rows_per_exec
            active_conns = max(2, int(round(14 * load)))

            if missing_cache_inc and caller_svc == missing_cache_inc.affected_service and qtype == "SELECT":
                intensity = missing_cache_inc.config.intensity
                exec_count = int(exec_count * 9.5 * intensity)
                mean_ms *= 2.4 * intensity
                rows_scanned = exec_count * base_rows_per_exec
                active_conns += int(28 * intensity)

            if runaway_inc and caller_svc == runaway_inc.affected_service:
                intensity = runaway_inc.config.intensity
                exec_count = int(exec_count * 6.0 * intensity)
                mean_ms *= 8.5 * intensity
                rows_scanned = int(rows_scanned * 12.0 * intensity)
                active_conns += int(18 * intensity)

            db_rows.append(
                {
                    "simulation_run_id": run_id,
                    "timestamp": ts,
                    "database_name": "cloudsleuth_prod",
                    "caller_service": caller_svc,
                    "query_fingerprint": fingerprint,
                    "query_type": qtype,
                    "execution_count": exec_count,
                    "total_duration_ms": round(exec_count * mean_ms, 2),
                    "mean_duration_ms": round(mean_ms, 2),
                    "rows_scanned": rows_scanned,
                    "active_connections": active_conns,
                }
            )

        # 4. Flush hourly cloud costs at the end of each hour
        if (bucket_idx + 1) % buckets_per_hour == 0:
            hour_ts = ts.replace(minute=0, second=0, microsecond=0)
            cost_rows.extend(_compute_hourly_costs(run_id, hour_ts, hourly_acc, config.pricing))
            hourly_acc.clear()

    ground_truth_rows = [
        {
            "simulation_run_id": run_id,
            "scenario_type": inc.config.scenario_type.value,
            "affected_service": inc.affected_service,
            "severity": inc.config.severity,
            "start_time": inc.start_time,
            "end_time": inc.end_time,
            "trigger_commit_sha": inc.trigger_commit_sha,
            "root_cause_summary": inc.root_cause_summary,
            "config_snapshot": {
                "start_offset_hours": inc.config.start_offset_hours,
                "duration_hours": inc.config.duration_hours,
                "intensity": inc.config.intensity,
            },
        }
        for inc in resolved_incidents
    ]

    run_metadata = {
        "id": run_id,
        "name": config.name,
        "seed": config.seed,
        "is_control": config.is_control,
        "start_time": config.start_time,
        "end_time": end_time,
        "interval_minutes": config.interval_minutes,
        "pricing_assumptions": config.pricing.to_dict(),
    }

    return GeneratedDataset(
        run_id=run_id,
        run_metadata=run_metadata,
        infrastructure_metrics=infra_rows,
        api_request_logs=api_rows,
        database_query_activity=db_rows,
        cloud_cost_records=cost_rows,
        developer_commits=commits,
        deployment_records=deployments,
        ground_truth_incidents=ground_truth_rows,
    )


def _bulk_insert_chunked(
    session: Session, model: type[Any], rows: list[dict[str, Any]], batch_size: int = 2000
) -> None:
    for start in range(0, len(rows), batch_size):
        session.bulk_insert_mappings(model, rows[start : start + batch_size])


def persist_dataset(session: Session, dataset: GeneratedDataset) -> uuid.UUID:
    """Persist a GeneratedDataset atomically into PostgreSQL."""
    run = SimulationRun(**dataset.run_metadata)
    session.add(run)
    session.flush()

    _bulk_insert_chunked(session, InfrastructureMetric, dataset.infrastructure_metrics)
    _bulk_insert_chunked(session, ApiRequestLog, dataset.api_request_logs)
    _bulk_insert_chunked(session, DatabaseQueryActivity, dataset.database_query_activity)
    _bulk_insert_chunked(session, CloudCostRecord, dataset.cloud_cost_records)
    _bulk_insert_chunked(session, DeveloperCommit, dataset.developer_commits)
    _bulk_insert_chunked(session, DeploymentRecord, dataset.deployment_records)

    if dataset.ground_truth_incidents:
        _bulk_insert_chunked(session, GroundTruthIncident, dataset.ground_truth_incidents)

    session.commit()
    logger.info("Persisted simulation run %s (%s)", dataset.run_id, dataset.run_metadata["name"])
    return dataset.run_id


def reset_simulation_data(session: Session, run_id: uuid.UUID | None = None) -> int:
    """Delete one simulation run (or all runs if run_id is None) and cascade child rows."""
    child_models = (
        GroundTruthIncident,
        InfrastructureMetric,
        ApiRequestLog,
        DatabaseQueryActivity,
        CloudCostRecord,
        DeveloperCommit,
        DeploymentRecord,
    )
    for model in child_models:
        child_stmt = delete(model)
        if run_id is not None:
            child_stmt = child_stmt.where(model.simulation_run_id == run_id)
        session.execute(child_stmt)

    stmt = delete(SimulationRun)
    if run_id is not None:
        stmt = stmt.where(SimulationRun.id == run_id)
    result = session.execute(stmt)
    session.commit()
    return int(result.rowcount or 0)


def inspect_simulation_runs(
    session: Session, include_ground_truth: bool = False
) -> list[dict[str, Any]]:
    """Inspect persisted simulation runs without exposing ground-truth labels by default."""
    runs = session.execute(
        select(SimulationRun).order_by(SimulationRun.created_at.desc())
    ).scalars().all()

    summaries: list[dict[str, Any]] = []
    for run in runs:
        entry: dict[str, Any] = {
            "id": str(run.id),
            "name": run.name,
            "seed": run.seed,
            "is_control": run.is_control,
            "start_time": run.start_time.isoformat(),
            "end_time": run.end_time.isoformat(),
            "interval_minutes": run.interval_minutes,
            "counts": {
                "infrastructure_metrics": session.scalar(
                    select(func.count(InfrastructureMetric.id)).where(
                        InfrastructureMetric.simulation_run_id == run.id
                    )
                ),
                "api_request_logs": session.scalar(
                    select(func.count(ApiRequestLog.id)).where(
                        ApiRequestLog.simulation_run_id == run.id
                    )
                ),
                "database_query_activity": session.scalar(
                    select(func.count(DatabaseQueryActivity.id)).where(
                        DatabaseQueryActivity.simulation_run_id == run.id
                    )
                ),
                "cloud_cost_records": session.scalar(
                    select(func.count(CloudCostRecord.id)).where(
                        CloudCostRecord.simulation_run_id == run.id
                    )
                ),
                "developer_commits": session.scalar(
                    select(func.count(DeveloperCommit.id)).where(
                        DeveloperCommit.simulation_run_id == run.id
                    )
                ),
                "deployment_records": session.scalar(
                    select(func.count(DeploymentRecord.id)).where(
                        DeploymentRecord.simulation_run_id == run.id
                    )
                ),
            },
        }
        if include_ground_truth:
            gt_rows = session.execute(
                select(GroundTruthIncident)
                .where(GroundTruthIncident.simulation_run_id == run.id)
                .order_by(GroundTruthIncident.start_time)
            ).scalars().all()
            entry["ground_truth_incidents"] = [
                {
                    "scenario_type": gt.scenario_type,
                    "affected_service": gt.affected_service,
                    "severity": gt.severity,
                    "start_time": gt.start_time.isoformat(),
                    "end_time": gt.end_time.isoformat(),
                }
                for gt in gt_rows
            ]
        summaries.append(entry)
    return summaries

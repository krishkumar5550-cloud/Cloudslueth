from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    ApiRequestLog,
    DatabaseQueryActivity,
    DetectedIncident,
    InfrastructureMetric,
    SimulatorServiceState,
)


class UnknownActionError(Exception):
    """Raised when a remediation action type is not in the allowlist."""


class PreconditionFailedError(Exception):
    """Raised when an action precondition check fails."""


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


# --- Pydantic parameter schemas for each allowlisted action ---


class RestoreCacheConfigParams(BaseModel):
    cache_enabled: bool = True
    cache_ttl_seconds: int = Field(default=300, ge=30, le=3600)


class ApplyRetryPolicyParams(BaseModel):
    retry_policy: Literal["exponential_backoff_jitter"] = "exponential_backoff_jitter"
    max_retries: int = Field(default=3, ge=1, le=5)


class PauseBackgroundJobParams(BaseModel):
    graceful: bool = True
    drain_timeout_seconds: int = Field(default=60, ge=10, le=600)


class RestartSimulatedServiceParams(BaseModel):
    rolling: bool = True


class ApplyRateLimitingParams(BaseModel):
    rate_limit_rps: int = Field(default=250, ge=10, le=5000)


@dataclass(frozen=True)
class ActionDefinition:
    action_type: str
    display_name: str
    description: str
    expected_result: str
    potential_risks: str
    params_schema: type[BaseModel]
    precondition: Callable[[Session, uuid.UUID, str, BaseModel], None]
    execute: Callable[
        [Session, uuid.UUID, str, SimulatorServiceState, DetectedIncident, BaseModel, datetime, int],
        dict[str, Any],
    ]
    verify: Callable[
        [Session, uuid.UUID, str, DetectedIncident, datetime, int],
        dict[str, Any],
    ]


def _get_baseline_and_incident_metrics(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    incident: DetectedIncident,
) -> tuple[list[InfrastructureMetric], list[InfrastructureMetric]]:
    start_utc = _ensure_utc(incident.start_time)
    end_utc = _ensure_utc(incident.end_time)
    baseline_start = start_utc - timedelta(hours=24)

    baseline = session.execute(
        select(InfrastructureMetric).where(
            InfrastructureMetric.simulation_run_id == sim_run_id,
            InfrastructureMetric.service_name == service_name,
            InfrastructureMetric.timestamp >= baseline_start,
            InfrastructureMetric.timestamp < start_utc,
        )
    ).scalars().all()
    during = session.execute(
        select(InfrastructureMetric).where(
            InfrastructureMetric.simulation_run_id == sim_run_id,
            InfrastructureMetric.service_name == service_name,
            InfrastructureMetric.timestamp >= start_utc,
            InfrastructureMetric.timestamp <= end_utc,
        )
    ).scalars().all()
    return baseline, during


def _get_recovery_metrics(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    recovery_start: datetime,
    recovery_buckets: int,
) -> list[InfrastructureMetric]:
    rec_end = recovery_start + timedelta(minutes=15 * recovery_buckets)
    return session.execute(
        select(InfrastructureMetric)
        .where(
            InfrastructureMetric.simulation_run_id == sim_run_id,
            InfrastructureMetric.service_name == service_name,
            InfrastructureMetric.timestamp >= recovery_start,
            InfrastructureMetric.timestamp < rec_end,
        )
        .order_by(InfrastructureMetric.timestamp.asc())
    ).scalars().all()


def _common_service_precondition(
    session: Session, sim_run_id: uuid.UUID, service_name: str, params: BaseModel
) -> None:
    exists = session.execute(
        select(InfrastructureMetric.id)
        .where(
            InfrastructureMetric.simulation_run_id == sim_run_id,
            InfrastructureMetric.service_name == service_name,
        )
        .limit(1)
    ).first()
    if exists is None:
        raise PreconditionFailedError(
            f"No simulator metrics found for service '{service_name}' in run {sim_run_id}."
        )


def _baseline_ref_metric(
    baseline: list[InfrastructureMetric], resource_type_default: str = "api_service"
) -> dict[str, float]:
    if not baseline:
        return {
            "cpu": 25.0,
            "mem_pct": 45.0,
            "mem_mb": 3600.0,
            "iops": 110.0,
            "storage_gb": 20.0,
            "net_in": 95.0,
            "net_out": 130.0,
            "cache_hit": 92.0,
            "queue_depth": 2.0,
            "instances": 2.0,
        }
    cache_vals = [m.cache_hit_rate_pct for m in baseline if m.cache_hit_rate_pct is not None]
    return {
        "cpu": median(m.cpu_utilization_pct for m in baseline),
        "mem_pct": median(m.memory_utilization_pct for m in baseline),
        "mem_mb": median(m.memory_used_mb for m in baseline),
        "iops": median(m.disk_iops for m in baseline),
        "storage_gb": median(m.storage_used_gb for m in baseline),
        "net_in": median(m.network_in_mb for m in baseline),
        "net_out": median(m.network_out_mb for m in baseline),
        "cache_hit": median(cache_vals) if cache_vals else 92.0,
        "queue_depth": median(float(m.queue_depth) for m in baseline),
        "instances": median(float(m.active_instances) for m in baseline),
    }


def _append_recovery_metric_buckets(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    resource_type: str,
    recovery_start: datetime,
    recovery_buckets: int,
    values: dict[str, float],
    has_cache: bool,
) -> None:
    for i in range(recovery_buckets):
        ts = recovery_start + timedelta(minutes=15 * i)
        session.add(
            InfrastructureMetric(
                simulation_run_id=sim_run_id,
                timestamp=ts,
                service_name=service_name,
                resource_type=resource_type,
                cpu_utilization_pct=round(values["cpu"], 2),
                memory_utilization_pct=round(values["mem_pct"], 2),
                memory_used_mb=round(values["mem_mb"], 2),
                disk_iops=round(values["iops"], 2),
                storage_used_gb=round(values["storage_gb"], 2),
                network_in_mb=round(values["net_in"], 2),
                network_out_mb=round(values["net_out"], 2),
                active_instances=max(1, int(round(values["instances"]))),
                queue_depth=max(0, int(round(values["queue_depth"]))),
                cache_hit_rate_pct=round(values["cache_hit"], 2) if has_cache else None,
            )
        )


def _append_recovery_api_buckets(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    recovery_start: datetime,
    recovery_buckets: int,
    request_count: int,
    latency_ms: float,
    retry_count: int,
    status_code: int = 200,
) -> None:
    for i in range(recovery_buckets):
        ts = recovery_start + timedelta(minutes=15 * i)
        session.add(
            ApiRequestLog(
                simulation_run_id=sim_run_id,
                timestamp=ts,
                service_name=service_name,
                endpoint="/recovered",
                http_method="GET",
                status_code=status_code,
                request_count=request_count,
                latency_ms=round(latency_ms, 2),
                retry_count=retry_count,
                client_type="internal",
                trace_id=f"rec-{uuid.uuid4().hex[:16]}",
            )
        )


# --- 1. restore_cache_config ---


def _exec_restore_cache(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    state: SimulatorServiceState,
    incident: DetectedIncident,
    params: BaseModel,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    p: RestoreCacheConfigParams = params  # type: ignore[assignment]
    state.cache_enabled = p.cache_enabled
    state.cache_ttl_seconds = p.cache_ttl_seconds
    state.updated_at = datetime.now(timezone.utc)

    baseline, _ = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    ref = _baseline_ref_metric(baseline)
    ref["cache_hit"] = max(88.0, ref["cache_hit"])
    _append_recovery_metric_buckets(
        session, sim_run_id, service_name, "api_service", recovery_start, recovery_buckets, ref, True
    )
    for i in range(recovery_buckets):
        ts = recovery_start + timedelta(minutes=15 * i)
        session.add(
            DatabaseQueryActivity(
                simulation_run_id=sim_run_id,
                timestamp=ts,
                database_name="cloudsleuth_prod",
                caller_service=service_name,
                query_fingerprint="SELECT * FROM products WHERE category_id = $1 LIMIT 50",
                query_type="SELECT",
                execution_count=115,
                total_duration_ms=276.0,
                mean_duration_ms=2.4,
                rows_scanned=20700,
                active_connections=12,
            )
        )
    return {"action": "restore_cache_config", "cache_ttl_seconds": p.cache_ttl_seconds}


def _verify_restore_cache(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    incident: DetectedIncident,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    baseline, during = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    recovery = _get_recovery_metrics(session, sim_run_id, service_name, recovery_start, recovery_buckets)
    base_hit = _baseline_ref_metric(baseline)["cache_hit"]
    inc_hits = [m.cache_hit_rate_pct for m in during if m.cache_hit_rate_pct is not None]
    rec_hits = [m.cache_hit_rate_pct for m in recovery if m.cache_hit_rate_pct is not None]
    sustained = len([h for h in rec_hits if h >= 75.0])
    recovered = len(rec_hits) >= 2 and sustained >= 2
    return {
        "recovered": recovered,
        "sustained_buckets": sustained,
        "primary_metric": "cache_hit_rate_pct",
        "baseline_value": round(base_hit, 2),
        "incident_value": round(median(inc_hits), 2) if inc_hits else None,
        "post_remediation_value": round(median(rec_hits), 2) if rec_hits else None,
        "summary": (
            "Cache hit rate recovered and remained >= 75% across post-remediation buckets."
            if recovered
            else "Cache hit rate did not recover to >= 75% across at least 2 consecutive buckets."
        ),
    }


# --- 2. apply_retry_policy ---


def _exec_apply_retry_policy(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    state: SimulatorServiceState,
    incident: DetectedIncident,
    params: BaseModel,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    p: ApplyRetryPolicyParams = params  # type: ignore[assignment]
    state.retry_policy = p.retry_policy
    state.max_retries = p.max_retries
    state.updated_at = datetime.now(timezone.utc)

    baseline, _ = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    ref = _baseline_ref_metric(baseline)
    _append_recovery_metric_buckets(
        session, sim_run_id, service_name, "api_service", recovery_start, recovery_buckets, ref, True
    )
    _append_recovery_api_buckets(
        session, sim_run_id, service_name, recovery_start, recovery_buckets, 180, 28.0, 2, 200
    )
    return {"action": "apply_retry_policy", "retry_policy": p.retry_policy, "max_retries": p.max_retries}


def _verify_apply_retry_policy(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    incident: DetectedIncident,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    baseline, during = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    recovery = _get_recovery_metrics(session, sim_run_id, service_name, recovery_start, recovery_buckets)
    base_cpu = _baseline_ref_metric(baseline)["cpu"]
    rec_cpus = [m.cpu_utilization_pct for m in recovery]
    inc_cpus = [m.cpu_utilization_pct for m in during]

    rec_end = recovery_start + timedelta(minutes=15 * recovery_buckets)
    rec_logs = session.execute(
        select(ApiRequestLog).where(
            ApiRequestLog.simulation_run_id == sim_run_id,
            ApiRequestLog.service_name == service_name,
            ApiRequestLog.timestamp >= recovery_start,
            ApiRequestLog.timestamp < rec_end,
        )
    ).scalars().all()
    total_reqs = sum(r.request_count for r in rec_logs)
    retry_rate = (sum(r.retry_count for r in rec_logs) / total_reqs) if total_reqs > 0 else 1.0
    error_rate = (
        sum(r.request_count for r in rec_logs if r.status_code >= 400) / total_reqs
        if total_reqs > 0
        else 1.0
    )
    sustained = len([c for c in rec_cpus if c <= max(50.0, base_cpu * 1.4)])
    recovered = sustained >= 2 and retry_rate < 0.05 and error_rate < 0.05
    return {
        "recovered": recovered,
        "sustained_buckets": sustained,
        "primary_metric": "api_retry_rate",
        "baseline_cpu_pct": round(base_cpu, 2),
        "incident_cpu_pct": round(median(inc_cpus), 2) if inc_cpus else None,
        "post_remediation_cpu_pct": round(median(rec_cpus), 2) if rec_cpus else None,
        "post_remediation_retry_rate": round(retry_rate, 4),
        "post_remediation_error_rate": round(error_rate, 4),
        "summary": (
            "Retry rate, error rate, and CPU recovered toward baseline."
            if recovered
            else "Retry storm metrics did not recover toward baseline."
        ),
    }


# --- 3. pause_background_job ---


def _exec_pause_background_job(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    state: SimulatorServiceState,
    incident: DetectedIncident,
    params: BaseModel,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    p: PauseBackgroundJobParams = params  # type: ignore[assignment]
    state.job_paused = True
    state.updated_at = datetime.now(timezone.utc)

    baseline, _ = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    ref = _baseline_ref_metric(baseline)
    ref["cpu"] = min(ref["cpu"], 12.0)
    ref["queue_depth"] = 0.0
    _append_recovery_metric_buckets(
        session, sim_run_id, service_name, "background_job", recovery_start, recovery_buckets, ref, False
    )
    return {"action": "pause_background_job", "graceful": p.graceful}


def _verify_pause_background_job(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    incident: DetectedIncident,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    baseline, during = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    recovery = _get_recovery_metrics(session, sim_run_id, service_name, recovery_start, recovery_buckets)
    base_cpu = _baseline_ref_metric(baseline)["cpu"]
    rec_cpus = [m.cpu_utilization_pct for m in recovery]
    inc_cpus = [m.cpu_utilization_pct for m in during]
    rec_queues = [m.queue_depth for m in recovery]
    sustained = len([m for m in recovery if m.cpu_utilization_pct < 40.0 and m.queue_depth <= 5])
    recovered = sustained >= 2
    return {
        "recovered": recovered,
        "sustained_buckets": sustained,
        "primary_metric": "cpu_utilization_pct",
        "baseline_cpu_pct": round(base_cpu, 2),
        "incident_cpu_pct": round(median(inc_cpus), 2) if inc_cpus else None,
        "post_remediation_cpu_pct": round(median(rec_cpus), 2) if rec_cpus else None,
        "post_remediation_queue_depth": round(median(rec_queues), 2) if rec_queues else None,
        "summary": (
            "Background job paused; CPU and queue depth returned to normal."
            if recovered
            else "Background job CPU or queue depth remained elevated."
        ),
    }


# --- 4. restart_simulated_service ---


def _exec_restart_service(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    state: SimulatorServiceState,
    incident: DetectedIncident,
    params: BaseModel,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    p: RestartSimulatedServiceParams = params  # type: ignore[assignment]
    state.restart_count += 1
    state.last_restarted_at = datetime.now(timezone.utc)
    state.updated_at = datetime.now(timezone.utc)

    baseline, _ = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    ref = _baseline_ref_metric(baseline)
    ref["mem_pct"] = min(ref["mem_pct"], 46.0)
    _append_recovery_metric_buckets(
        session, sim_run_id, service_name, "api_service", recovery_start, recovery_buckets, ref, False
    )
    _append_recovery_api_buckets(
        session, sim_run_id, service_name, recovery_start, recovery_buckets, 175, 29.0, 0, 200
    )
    return {"action": "restart_simulated_service", "rolling": p.rolling, "restart_count": state.restart_count}


def _verify_restart_service(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    incident: DetectedIncident,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    baseline, during = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    recovery = _get_recovery_metrics(session, sim_run_id, service_name, recovery_start, recovery_buckets)
    base_mem = _baseline_ref_metric(baseline)["mem_pct"]
    inc_mems = [m.memory_utilization_pct for m in during]
    rec_mems = [m.memory_utilization_pct for m in recovery]
    sustained = len([m for m in rec_mems if m <= max(60.0, base_mem * 1.25)])
    recovered = sustained >= 2
    return {
        "recovered": recovered,
        "sustained_buckets": sustained,
        "primary_metric": "memory_utilization_pct",
        "baseline_mem_pct": round(base_mem, 2),
        "incident_mem_pct": round(max(inc_mems), 2) if inc_mems else None,
        "post_remediation_mem_pct": round(median(rec_mems), 2) if rec_mems else None,
        "summary": (
            "Service restart cleared memory growth and stabilized utilization."
            if recovered
            else "Memory utilization remained elevated after simulated restart."
        ),
    }


# --- 5. apply_rate_limiting ---


def _exec_apply_rate_limiting(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    state: SimulatorServiceState,
    incident: DetectedIncident,
    params: BaseModel,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    p: ApplyRateLimitingParams = params  # type: ignore[assignment]
    state.rate_limit_enabled = True
    state.rate_limit_rps = p.rate_limit_rps
    state.updated_at = datetime.now(timezone.utc)

    baseline, _ = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    ref = _baseline_ref_metric(baseline)
    _append_recovery_metric_buckets(
        session, sim_run_id, service_name, "api_service", recovery_start, recovery_buckets, ref, False
    )
    _append_recovery_api_buckets(
        session, sim_run_id, service_name, recovery_start, recovery_buckets, 190, 31.0, 0, 200
    )
    return {"action": "apply_rate_limiting", "rate_limit_rps": p.rate_limit_rps}


def _verify_apply_rate_limiting(
    session: Session,
    sim_run_id: uuid.UUID,
    service_name: str,
    incident: DetectedIncident,
    recovery_start: datetime,
    recovery_buckets: int,
) -> dict[str, Any]:
    baseline, during = _get_baseline_and_incident_metrics(session, sim_run_id, service_name, incident)
    recovery = _get_recovery_metrics(session, sim_run_id, service_name, recovery_start, recovery_buckets)
    base_cpu = _baseline_ref_metric(baseline)["cpu"]
    inc_cpus = [m.cpu_utilization_pct for m in during]
    rec_cpus = [m.cpu_utilization_pct for m in recovery]
    sustained = len([c for c in rec_cpus if c <= max(50.0, base_cpu * 1.4)])
    recovered = sustained >= 2
    return {
        "recovered": recovered,
        "sustained_buckets": sustained,
        "primary_metric": "cpu_utilization_pct",
        "baseline_cpu_pct": round(base_cpu, 2),
        "incident_cpu_pct": round(median(inc_cpus), 2) if inc_cpus else None,
        "post_remediation_cpu_pct": round(median(rec_cpus), 2) if rec_cpus else None,
        "summary": (
            "Rate limiting reduced ingress load and CPU returned toward baseline."
            if recovered
            else "CPU remained elevated after applying simulated rate limiting."
        ),
    }


ALLOWLISTED_ACTIONS: dict[str, ActionDefinition] = {
    "restore_cache_config": ActionDefinition(
        action_type="restore_cache_config",
        display_name="Restore previous cache configuration",
        description="Re-enable cache lookup and restore default TTL in simulator state.",
        expected_result="Cache hit rate recovers toward ~92%, reducing database SELECT load and API latency.",
        potential_risks="Brief cache warm-up latency spike and temporary DB load until keys repopulate.",
        params_schema=RestoreCacheConfigParams,
        precondition=_common_service_precondition,
        execute=_exec_restore_cache,
        verify=_verify_restore_cache,
    ),
    "apply_retry_policy": ActionDefinition(
        action_type="apply_retry_policy",
        display_name="Apply predefined retry policy",
        description="Switch simulated service retry configuration to exponential backoff with jitter.",
        expected_result="Retry amplification stops, reducing CPU, error rate, and egress cost.",
        potential_risks="Slightly longer client tail wait on genuine transient upstream failures.",
        params_schema=ApplyRetryPolicyParams,
        precondition=_common_service_precondition,
        execute=_exec_apply_retry_policy,
        verify=_verify_apply_retry_policy,
    ),
    "pause_background_job": ActionDefinition(
        action_type="pause_background_job",
        display_name="Pause the simulated job",
        description="Gracefully pause the runaway simulated background worker.",
        expected_result="Worker CPU and queue backlog drop immediately, relieving DB scan pressure.",
        potential_risks="Background processing backlog is deferred until the job is fixed and resumed.",
        params_schema=PauseBackgroundJobParams,
        precondition=_common_service_precondition,
        execute=_exec_pause_background_job,
        verify=_verify_pause_background_job,
    ),
    "restart_simulated_service": ActionDefinition(
        action_type="restart_simulated_service",
        display_name="Restart the simulated service",
        description="Perform a rolling restart of the simulated service to release retained memory.",
        expected_result="Memory utilization resets to baseline and latency normalizes.",
        potential_risks="In-memory state is cleared; underlying leak may recur until patched.",
        params_schema=RestartSimulatedServiceParams,
        precondition=_common_service_precondition,
        execute=_exec_restart_service,
        verify=_verify_restart_service,
    ),
    "apply_rate_limiting": ActionDefinition(
        action_type="apply_rate_limiting",
        display_name="Apply simulated rate limiting",
        description="Enable request rate limiting on the simulated gateway/API service.",
        expected_result="Burst traffic is throttled, restoring CPU and latency toward baseline.",
        potential_risks="Some legitimate burst requests may receive HTTP 429 responses.",
        params_schema=ApplyRateLimitingParams,
        precondition=_common_service_precondition,
        execute=_exec_apply_rate_limiting,
        verify=_verify_apply_rate_limiting,
    ),
}


def get_action_definition(action_type: str) -> ActionDefinition:
    action = ALLOWLISTED_ACTIONS.get(action_type)
    if action is None:
        raise UnknownActionError(
            f"Action '{action_type}' is not in the remediation allowlist."
        )
    return action

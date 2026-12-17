from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from statistics import median
from typing import Any, Callable

from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    ApiRequestLog,
    CloudCostRecord,
    DatabaseQueryActivity,
    DeploymentRecord,
    DeveloperCommit,
    InfrastructureMetric,
)


class ToolValidationError(Exception):
    """Raised when tool arguments fail Pydantic validation."""


class ToolTimeoutError(Exception):
    """Raised when a tool execution exceeds its configured timeout."""


@dataclass(frozen=True)
class EvidenceRecord:
    """A verified, real database record retrieved by a read-only tool."""

    source_table: str
    source_record_id: str
    source_ref: str
    evidence_type: str
    timestamp: datetime
    summary: str
    raw_excerpt: dict[str, Any]


@dataclass
class ToolOutput:
    """Structured output returned by an investigation tool."""

    tool_name: str
    summary: str
    data: dict[str, Any]
    evidence: list[EvidenceRecord] = field(default_factory=list)


class MetricsCostToolArgs(BaseModel):
    simulation_run_id: uuid.UUID
    service_name: str = Field(min_length=1, max_length=80)
    start_time: datetime
    end_time: datetime
    baseline_hours: float = Field(default=24.0, ge=1.0, le=168.0)
    limit: int = Field(default=50, ge=1, le=200)

    @model_validator(mode="after")
    def validate_window(self) -> "MetricsCostToolArgs":
        if self.end_time < self.start_time:
            raise ValueError("end_time must be >= start_time")
        return self


class LogAnalyzerToolArgs(BaseModel):
    simulation_run_id: uuid.UUID
    service_name: str = Field(min_length=1, max_length=80)
    start_time: datetime
    end_time: datetime
    limit: int = Field(default=40, ge=1, le=200)

    @model_validator(mode="after")
    def validate_window(self) -> "LogAnalyzerToolArgs":
        if self.end_time < self.start_time:
            raise ValueError("end_time must be >= start_time")
        return self


class DeploymentCommitToolArgs(BaseModel):
    simulation_run_id: uuid.UUID
    service_name: str = Field(min_length=1, max_length=80)
    start_time: datetime
    end_time: datetime
    lookback_hours: float = Field(default=4.0, ge=0.25, le=72.0)
    limit: int = Field(default=30, ge=1, le=200)

    @model_validator(mode="after")
    def validate_window(self) -> "DeploymentCommitToolArgs":
        if self.end_time < self.start_time:
            raise ValueError("end_time must be >= start_time")
        return self


def _ensure_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _sanitize_untrusted_text(value: str | None, max_len: int = 300) -> str:
    """Strip control characters and truncate untrusted log/commit text before LLM exposure."""
    if not value:
        return ""
    cleaned = "".join(ch if (ord(ch) >= 32 and ord(ch) != 127) else " " for ch in value)
    return cleaned[:max_len]


def metrics_and_cost_analyzer(session: Session, args: MetricsCostToolArgs) -> ToolOutput:
    """Tool A: Read-only analyzer for infrastructure metrics and cloud cost records."""
    baseline_start = args.start_time - timedelta(hours=args.baseline_hours)

    baseline_metrics = session.execute(
        select(InfrastructureMetric)
        .where(
            InfrastructureMetric.simulation_run_id == args.simulation_run_id,
            InfrastructureMetric.service_name == args.service_name,
            InfrastructureMetric.timestamp >= baseline_start,
            InfrastructureMetric.timestamp < args.start_time,
        )
        .order_by(InfrastructureMetric.timestamp.asc())
    ).scalars().all()

    incident_metrics = session.execute(
        select(InfrastructureMetric)
        .where(
            InfrastructureMetric.simulation_run_id == args.simulation_run_id,
            InfrastructureMetric.service_name == args.service_name,
            InfrastructureMetric.timestamp >= args.start_time,
            InfrastructureMetric.timestamp <= args.end_time,
        )
        .order_by(InfrastructureMetric.timestamp.asc())
        .limit(args.limit)
    ).scalars().all()

    # Compute baseline vs incident metric comparisons
    metric_comparisons: dict[str, dict[str, float | None]] = {}
    for field_name in (
        "cpu_utilization_pct",
        "memory_utilization_pct",
        "disk_iops",
        "network_out_mb",
        "queue_depth",
        "cache_hit_rate_pct",
    ):
        base_vals = [float(getattr(r, field_name)) for r in baseline_metrics if getattr(r, field_name) is not None]
        inc_vals = [float(getattr(r, field_name)) for r in incident_metrics if getattr(r, field_name) is not None]
        if not inc_vals:
            continue
        base_med = round(median(base_vals), 2) if base_vals else None
        inc_peak = round(max(inc_vals), 2)
        inc_min = round(min(inc_vals), 2)
        inc_avg = round(sum(inc_vals) / len(inc_vals), 2)
        metric_comparisons[field_name] = {
            "baseline_median": base_med,
            "incident_avg": inc_avg,
            "incident_peak": inc_peak,
            "incident_min": inc_min,
        }

    # Cost analysis
    cost_window_start = args.start_time.replace(minute=0, second=0, microsecond=0)
    cost_baseline_start = cost_window_start - timedelta(hours=args.baseline_hours)

    baseline_costs = session.execute(
        select(CloudCostRecord)
        .where(
            CloudCostRecord.simulation_run_id == args.simulation_run_id,
            CloudCostRecord.service_name == args.service_name,
            CloudCostRecord.timestamp >= cost_baseline_start,
            CloudCostRecord.timestamp < cost_window_start,
        )
    ).scalars().all()

    incident_costs = session.execute(
        select(CloudCostRecord)
        .where(
            CloudCostRecord.simulation_run_id == args.simulation_run_id,
            CloudCostRecord.service_name == args.service_name,
            CloudCostRecord.timestamp >= cost_window_start,
            CloudCostRecord.timestamp <= args.end_time,
        )
        .order_by(CloudCostRecord.timestamp.asc())
        .limit(args.limit)
    ).scalars().all()

    def _sum_by_hour(rows: list[CloudCostRecord]) -> dict[datetime, float]:
        hourly: dict[datetime, float] = {}
        for r in rows:
            hourly[r.timestamp] = hourly.get(r.timestamp, 0.0) + float(r.cost_usd)
        return hourly

    base_hourly = _sum_by_hour(baseline_costs)
    inc_hourly = _sum_by_hour(incident_costs)

    baseline_hourly_median = median(base_hourly.values()) if base_hourly else 0.0
    incident_total_cost = sum(inc_hourly.values())
    expected_baseline_cost = baseline_hourly_median * max(1, len(inc_hourly)) if inc_hourly else 0.0
    additional_cost_usd = round(max(0.0, incident_total_cost - expected_baseline_cost), 4)

    evidence: list[EvidenceRecord] = []
    # Select up to 6 representative peak/anomalous metric records
    if incident_metrics:
        sorted_by_cpu = sorted(incident_metrics, key=lambda r: r.cpu_utilization_pct, reverse=True)
        selected_metrics = sorted_by_cpu[:3]
        if incident_metrics[0] not in selected_metrics:
            selected_metrics.append(incident_metrics[0])
        if incident_metrics[-1] not in selected_metrics:
            selected_metrics.append(incident_metrics[-1])
        for row in selected_metrics[:5]:
            ref = f"infrastructure_metrics:{row.id}"
            evidence.append(
                EvidenceRecord(
                    source_table="infrastructure_metrics",
                    source_record_id=str(row.id),
                    source_ref=ref,
                    evidence_type="metric",
                    timestamp=_ensure_utc(row.timestamp),
                    summary=(
                        f"{row.service_name} CPU={row.cpu_utilization_pct:.1f}%, "
                        f"Mem={row.memory_utilization_pct:.1f}%, "
                        f"IOPS={row.disk_iops:.1f}, CacheHit={row.cache_hit_rate_pct}"
                    ),
                    raw_excerpt={
                        "id": row.id,
                        "timestamp": _ensure_utc(row.timestamp).isoformat(),
                        "service_name": row.service_name,
                        "cpu_utilization_pct": row.cpu_utilization_pct,
                        "memory_utilization_pct": row.memory_utilization_pct,
                        "disk_iops": row.disk_iops,
                        "network_out_mb": row.network_out_mb,
                        "queue_depth": row.queue_depth,
                        "cache_hit_rate_pct": row.cache_hit_rate_pct,
                    },
                )
            )

    for crow in sorted(incident_costs, key=lambda c: float(c.cost_usd), reverse=True)[:3]:
        ref = f"cloud_cost_records:{crow.id}"
        evidence.append(
            EvidenceRecord(
                source_table="cloud_cost_records",
                source_record_id=str(crow.id),
                source_ref=ref,
                evidence_type="cost",
                timestamp=_ensure_utc(crow.timestamp),
                summary=(
                    f"{crow.service_name} {crow.service_category} cost=${float(crow.cost_usd):.4f} "
                    f"({crow.usage_quantity} {crow.usage_unit})"
                ),
                raw_excerpt={
                    "id": crow.id,
                    "timestamp": _ensure_utc(crow.timestamp).isoformat(),
                    "service_category": crow.service_category,
                    "usage_quantity": crow.usage_quantity,
                    "cost_usd": float(crow.cost_usd),
                },
            )
        )

    summary = (
        f"Analyzed {len(incident_metrics)} incident metric records vs {len(baseline_metrics)} "
        f"historical baseline records and {len(incident_costs)} cost records for {args.service_name}. "
        f"Estimated additional cost: ${additional_cost_usd:.4f}."
    )
    return ToolOutput(
        tool_name="metrics_and_cost_analyzer",
        summary=summary,
        data={
            "service_name": args.service_name,
            "incident_metric_count": len(incident_metrics),
            "baseline_metric_count": len(baseline_metrics),
            "metric_comparisons": metric_comparisons,
            "incident_cost_record_count": len(incident_costs),
            "baseline_hourly_cost_median_usd": round(baseline_hourly_median, 4),
            "incident_total_cost_usd": round(incident_total_cost, 4),
            "estimated_additional_cost_usd": additional_cost_usd,
        },
        evidence=evidence,
    )


def log_analyzer(session: Session, args: LogAnalyzerToolArgs) -> ToolOutput:
    """Tool B: Read-only analyzer for API request logs and database query activity."""
    api_rows = session.execute(
        select(ApiRequestLog)
        .where(
            ApiRequestLog.simulation_run_id == args.simulation_run_id,
            ApiRequestLog.service_name == args.service_name,
            ApiRequestLog.timestamp >= args.start_time,
            ApiRequestLog.timestamp <= args.end_time,
        )
        .order_by(ApiRequestLog.status_code.desc(), ApiRequestLog.latency_ms.desc())
        .limit(args.limit)
    ).scalars().all()

    db_stmt = select(DatabaseQueryActivity).where(
        DatabaseQueryActivity.simulation_run_id == args.simulation_run_id,
        DatabaseQueryActivity.timestamp >= args.start_time,
        DatabaseQueryActivity.timestamp <= args.end_time,
    )
    if args.service_name != "postgres-primary":
        db_stmt = db_stmt.where(DatabaseQueryActivity.caller_service == args.service_name)
    db_rows = session.execute(
        db_stmt.order_by(DatabaseQueryActivity.total_duration_ms.desc()).limit(args.limit)
    ).scalars().all()

    total_requests = sum(r.request_count for r in api_rows)
    error_requests = sum(r.request_count for r in api_rows if r.status_code >= 400)
    total_retries = sum(r.retry_count for r in api_rows)
    peak_latency = max((r.latency_ms for r in api_rows), default=0.0)
    error_rate = round(error_requests / total_requests, 4) if total_requests > 0 else 0.0

    total_db_execs = sum(q.execution_count for q in db_rows)
    peak_db_mean_ms = max((q.mean_duration_ms for q in db_rows), default=0.0)

    evidence: list[EvidenceRecord] = []
    for row in api_rows[:5]:
        ref = f"api_request_logs:{row.id}"
        evidence.append(
            EvidenceRecord(
                source_table="api_request_logs",
                source_record_id=str(row.id),
                source_ref=ref,
                evidence_type="api_log",
                timestamp=_ensure_utc(row.timestamp),
                summary=(
                    f"{row.http_method} {_sanitize_untrusted_text(row.endpoint, 160)} status={row.status_code}, "
                    f"reqs={row.request_count}, retries={row.retry_count}, latency={row.latency_ms:.1f}ms"
                ),
                raw_excerpt={
                    "id": row.id,
                    "timestamp": _ensure_utc(row.timestamp).isoformat(),
                    "endpoint": _sanitize_untrusted_text(row.endpoint, 160),
                    "http_method": row.http_method,
                    "status_code": row.status_code,
                    "request_count": row.request_count,
                    "retry_count": row.retry_count,
                    "latency_ms": row.latency_ms,
                    "client_type": _sanitize_untrusted_text(row.client_type, 40),
                },
            )
        )

    for qrow in db_rows[:4]:
        ref = f"database_query_activity:{qrow.id}"
        evidence.append(
            EvidenceRecord(
                source_table="database_query_activity",
                source_record_id=str(qrow.id),
                source_ref=ref,
                evidence_type="db_query",
                timestamp=_ensure_utc(qrow.timestamp),
                summary=(
                    f"{qrow.caller_service} {qrow.query_type} execs={qrow.execution_count}, "
                    f"mean={qrow.mean_duration_ms:.2f}ms, rows_scanned={qrow.rows_scanned}"
                ),
                raw_excerpt={
                    "id": qrow.id,
                    "timestamp": _ensure_utc(qrow.timestamp).isoformat(),
                    "caller_service": qrow.caller_service,
                    "query_fingerprint": qrow.query_fingerprint,
                    "execution_count": qrow.execution_count,
                    "mean_duration_ms": qrow.mean_duration_ms,
                    "rows_scanned": qrow.rows_scanned,
                    "active_connections": qrow.active_connections,
                },
            )
        )

    summary = (
        f"Inspected {len(api_rows)} API log buckets (total_requests={total_requests}, "
        f"error_rate={error_rate:.2%}, retries={total_retries}, peak_latency={peak_latency:.1f}ms) "
        f"and {len(db_rows)} DB query records (total_execs={total_db_execs})."
    )
    return ToolOutput(
        tool_name="log_analyzer",
        summary=summary,
        data={
            "service_name": args.service_name,
            "api_log_count": len(api_rows),
            "total_requests": total_requests,
            "error_requests": error_requests,
            "error_rate": error_rate,
            "total_retries": total_retries,
            "peak_latency_ms": round(peak_latency, 2),
            "db_query_record_count": len(db_rows),
            "total_db_executions": total_db_execs,
            "peak_db_mean_duration_ms": round(peak_db_mean_ms, 2),
        },
        evidence=evidence,
    )


def deployment_and_commit_analyzer(
    session: Session, args: DeploymentCommitToolArgs
) -> ToolOutput:
    """Tool C: Read-only analyzer for deployments and developer commits near incident start."""
    window_start = args.start_time - timedelta(hours=args.lookback_hours)

    deployments = session.execute(
        select(DeploymentRecord)
        .where(
            DeploymentRecord.simulation_run_id == args.simulation_run_id,
            DeploymentRecord.service_name == args.service_name,
            DeploymentRecord.deployed_at >= window_start,
            DeploymentRecord.deployed_at <= args.end_time,
        )
        .order_by(DeploymentRecord.deployed_at.desc())
        .limit(args.limit)
    ).scalars().all()

    commits = session.execute(
        select(DeveloperCommit)
        .where(
            DeveloperCommit.simulation_run_id == args.simulation_run_id,
            DeveloperCommit.service_name == args.service_name,
            DeveloperCommit.committed_at >= window_start,
            DeveloperCommit.committed_at <= args.end_time,
        )
        .order_by(DeveloperCommit.committed_at.desc())
        .limit(args.limit)
    ).scalars().all()

    evidence: list[EvidenceRecord] = []
    for dep in deployments[:5]:
        ref = f"deployment_records:{dep.id}"
        evidence.append(
            EvidenceRecord(
                source_table="deployment_records",
                source_record_id=str(dep.id),
                source_ref=ref,
                evidence_type="deployment",
                timestamp=_ensure_utc(dep.deployed_at),
                summary=(
                    f"Deployment {dep.deployment_id} of {dep.service_name} {dep.version} "
                    f"(commit={dep.commit_sha[:8]}) by {dep.deployed_by}"
                ),
                raw_excerpt={
                    "id": dep.id,
                    "deployment_id": dep.deployment_id,
                    "service_name": dep.service_name,
                    "version": dep.version,
                    "commit_sha": dep.commit_sha,
                    "deployed_by": dep.deployed_by,
                    "deployed_at": _ensure_utc(dep.deployed_at).isoformat(),
                },
            )
        )

    for com in commits[:5]:
        ref = f"developer_commits:{com.id}"
        evidence.append(
            EvidenceRecord(
                source_table="developer_commits",
                source_record_id=str(com.id),
                source_ref=ref,
                evidence_type="commit",
                timestamp=_ensure_utc(com.committed_at),
                summary=(
                    f"Commit {com.commit_sha[:8]} by {_sanitize_untrusted_text(com.author, 80)}: "
                    f"{_sanitize_untrusted_text(com.message, 240)} "
                    f"(files={com.files_changed}, +{com.lines_added}/-{com.lines_deleted})"
                ),
                raw_excerpt={
                    "id": com.id,
                    "commit_sha": com.commit_sha,
                    "service_name": com.service_name,
                    "author": _sanitize_untrusted_text(com.author, 80),
                    "message": _sanitize_untrusted_text(com.message, 300),
                    "files_changed": com.files_changed,
                    "lines_added": com.lines_added,
                    "lines_deleted": com.lines_deleted,
                    "committed_at": _ensure_utc(com.committed_at).isoformat(),
                },
            )
        )

    summary = (
        f"Found {len(deployments)} deployment(s) and {len(commits)} commit(s) for "
        f"{args.service_name} between {window_start.isoformat()} and {args.end_time.isoformat()}."
    )
    return ToolOutput(
        tool_name="deployment_and_commit_analyzer",
        summary=summary,
        data={
            "service_name": args.service_name,
            "deployment_count": len(deployments),
            "commit_count": len(commits),
            "deployments": [
                {
                    "source_ref": f"deployment_records:{d.id}",
                    "deployment_id": d.deployment_id,
                    "version": d.version,
                    "commit_sha": d.commit_sha,
                    "deployed_at": _ensure_utc(d.deployed_at).isoformat(),
                }
                for d in deployments
            ],
            "commits": [
                {
                    "source_ref": f"developer_commits:{c.id}",
                    "commit_sha": c.commit_sha,
                    "author": c.author,
                    "message": c.message,
                    "committed_at": _ensure_utc(c.committed_at).isoformat(),
                }
                for c in commits
            ],
        },
        evidence=evidence,
    )


TOOL_SPECS: dict[str, tuple[type[BaseModel], Callable[[Session, Any], ToolOutput], str]] = {
    "metrics_and_cost_analyzer": (
        MetricsCostToolArgs,
        metrics_and_cost_analyzer,
        "Query historical infrastructure metrics, compare against baseline, and compute additional cloud cost.",
    ),
    "log_analyzer": (
        LogAnalyzerToolArgs,
        log_analyzer,
        "Search API request logs and database query activity within a time window.",
    ),
    "deployment_and_commit_analyzer": (
        DeploymentCommitToolArgs,
        deployment_and_commit_analyzer,
        "Retrieve deployments and developer commits near the incident start time.",
    ),
}


def execute_validated_tool(
    session: Session,
    tool_name: str,
    raw_arguments: dict[str, Any],
    timeout_seconds: float = 10.0,
) -> tuple[ToolOutput | None, str, float, str | None]:
    """Validate arguments and execute a registered read-only tool with elapsed timeout check.

    Returns: (tool_output, status, duration_ms, error_message)
    """
    if tool_name not in TOOL_SPECS:
        return None, "validation_error", 0.0, f"Unknown tool '{tool_name}'"

    schema_cls, fn, _ = TOOL_SPECS[tool_name]
    try:
        validated = schema_cls.model_validate(raw_arguments)
    except Exception as exc:
        return None, "validation_error", 0.0, f"Invalid tool arguments: {exc}"

    start = time.perf_counter()
    try:
        output = fn(session, validated)
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        if duration_ms > timeout_seconds * 1000.0:
            return (
                None,
                "timed_out",
                duration_ms,
                f"Tool '{tool_name}' exceeded timeout of {timeout_seconds}s",
            )
        return output, "succeeded", duration_ms, None
    except ToolTimeoutError as exc:
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return None, "timed_out", duration_ms, str(exc)
    except Exception as exc:
        duration_ms = round((time.perf_counter() - start) * 1000.0, 2)
        return None, "failed", duration_ms, str(exc)

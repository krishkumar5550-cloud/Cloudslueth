from __future__ import annotations

import logging
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.db.models import (
    AnomalyEvidence,
    ApiRequestLog,
    CloudCostRecord,
    DatabaseQueryActivity,
    DetectedIncident,
    DetectionRun,
    InfrastructureMetric,
    SimulationRun,
)
from app.detection.config import DetectionConfig
from app.detection.statistics import AnomalyPoint, detect_series_anomalies

logger = logging.getLogger(__name__)

SHARED_INFRA_SERVICES: frozenset[str] = frozenset(
    {"postgres-primary", "compute-api-pool", "compute-worker-pool"}
)


@dataclass
class DetectionSummary:
    detection_run_id: uuid.UUID
    simulation_run_id: uuid.UUID
    incidents_detected: int
    evidence_count: int


def _classify_severity(points: list[AnomalyPoint]) -> str:
    peak_z = max(abs(p.z_score) for p in points)
    distinct_categories = len({p.metric_category for p in points})
    has_error_spike = any(
        p.metric_name == "api_error_rate" and p.observed_value >= 0.15 for p in points
    )
    has_critical_cpu = any(
        p.metric_name == "cpu_utilization_pct" and p.observed_value >= 90.0 for p in points
    )

    if peak_z >= 10.0 or (distinct_categories >= 3 and (has_error_spike or has_critical_cpu)):
        return "critical"
    if peak_z >= 6.0 or distinct_categories >= 2 or has_error_spike or has_critical_cpu:
        return "high"
    if peak_z >= 4.0 or len(points) >= 4:
        return "medium"
    return "low"


def _build_title_and_reason(service_name: str, points: list[AnomalyPoint]) -> tuple[str, str]:
    by_metric: dict[str, AnomalyPoint] = {}
    for pt in points:
        prev = by_metric.get(pt.metric_name)
        if prev is None or abs(pt.z_score) > abs(prev.z_score):
            by_metric[pt.metric_name] = pt

    top_metrics = sorted(by_metric.values(), key=lambda p: abs(p.z_score), reverse=True)
    metric_names = ", ".join(m.metric_name for m in top_metrics[:3])
    title = f"Anomalous {metric_names} on {service_name}"

    highlights = [
        (
            f"{m.metric_name} ({m.service_name}): observed={m.observed_value:.2f} vs "
            f"baseline={m.baseline_median:.2f} ({m.pct_change:+.1f}%, z={m.z_score:.2f})"
        )
        for m in top_metrics[:5]
    ]
    start_ts = min(p.timestamp for p in points).isoformat()
    end_ts = max(p.timestamp for p in points).isoformat()
    reason = (
        f"Detected {len(points)} persistent anomalous observations across "
        f"{len(by_metric)} metric(s) between {start_ts} and {end_ts}. "
        f"Key signals: {'; '.join(highlights)}."
    )
    return title[:200], reason


def _cluster_service_anomalies(
    points: list[AnomalyPoint],
    cooldown_minutes: float,
) -> list[tuple[str, list[AnomalyPoint]]]:
    """Group anomalies per service and suppress duplicates within cooldown_minutes."""
    by_service: dict[str, list[AnomalyPoint]] = defaultdict(list)
    for pt in points:
        by_service[pt.service_name].append(pt)

    cooldown = timedelta(minutes=cooldown_minutes)
    clusters: list[tuple[str, list[AnomalyPoint]]] = []

    for service_name, svc_points in by_service.items():
        svc_points.sort(key=lambda p: p.timestamp)
        current_group: list[AnomalyPoint] = [svc_points[0]]
        group_end = svc_points[0].timestamp

        for pt in svc_points[1:]:
            if (pt.timestamp - group_end) <= cooldown:
                current_group.append(pt)
                if pt.timestamp > group_end:
                    group_end = pt.timestamp
            else:
                clusters.append((service_name, current_group))
                current_group = [pt]
                group_end = pt.timestamp

        clusters.append((service_name, current_group))

    return clusters


def _correlate_shared_infra(
    clusters: list[tuple[str, list[AnomalyPoint]]],
    correlation_window_minutes: float,
) -> list[tuple[str, list[AnomalyPoint]]]:
    """Merge shared-tier ripples (DB/compute pools) into overlapping primary service incidents."""
    window = timedelta(minutes=correlation_window_minutes)
    primary = [(svc, pts) for svc, pts in clusters if svc not in SHARED_INFRA_SERVICES]
    shared = [(svc, pts) for svc, pts in clusters if svc in SHARED_INFRA_SERVICES]

    primary_ranges: list[tuple[str, list[AnomalyPoint], datetime, datetime]] = [
        (svc, list(pts), min(p.timestamp for p in pts), max(p.timestamp for p in pts))
        for svc, pts in primary
    ]

    unmatched_shared: list[tuple[str, list[AnomalyPoint]]] = []
    for s_svc, s_pts in shared:
        s_start = min(p.timestamp for p in s_pts)
        s_end = max(p.timestamp for p in s_pts)

        best_idx: int | None = None
        best_overlap = float("-inf")
        for idx, (_, _, p_start, p_end) in enumerate(primary_ranges):
            if s_start <= p_end + window and s_end >= p_start - window:
                overlap_start = max(s_start, p_start)
                overlap_end = min(s_end, p_end)
                overlap_sec = (overlap_end - overlap_start).total_seconds()
                if overlap_sec > best_overlap:
                    best_overlap = overlap_sec
                    best_idx = idx

        if best_idx is not None:
            p_svc, p_pts, p_start, p_end = primary_ranges[best_idx]
            p_pts.extend(s_pts)
            primary_ranges[best_idx] = (
                p_svc,
                p_pts,
                min(p_start, s_start),
                max(p_end, s_end),
            )
        else:
            unmatched_shared.append((s_svc, s_pts))

    merged = [(svc, pts) for svc, pts, _, _ in primary_ranges] + unmatched_shared
    merged.sort(key=lambda item: min(p.timestamp for p in item[1]))
    return merged


class AnomalyDetectionEngine:
    """Statistical anomaly detection engine operating solely on investigation-accessible data."""

    def __init__(self, config: DetectionConfig | None = None) -> None:
        self.config = config or DetectionConfig()

    def _collect_series(
        self, session: Session, simulation_run_id: uuid.UUID
    ) -> dict[tuple[str, str], list[tuple[datetime, float | None]]]:
        series_map: dict[tuple[str, str], list[tuple[datetime, float | None]]] = defaultdict(list)

        # 1. Infrastructure metrics (CPU, memory, cache hit rate, queue depth)
        infra_rows = session.execute(
            select(InfrastructureMetric)
            .where(InfrastructureMetric.simulation_run_id == simulation_run_id)
            .order_by(InfrastructureMetric.timestamp)
        ).scalars()
        for row in infra_rows:
            series_map[(row.service_name, "cpu_utilization_pct")].append(
                (row.timestamp, row.cpu_utilization_pct)
            )
            series_map[(row.service_name, "memory_utilization_pct")].append(
                (row.timestamp, row.memory_utilization_pct)
            )
            if row.cache_hit_rate_pct is not None:
                series_map[(row.service_name, "cache_hit_rate_pct")].append(
                    (row.timestamp, row.cache_hit_rate_pct)
                )
            if row.resource_type == "background_job":
                series_map[(row.service_name, "queue_depth")].append(
                    (row.timestamp, float(row.queue_depth))
                )

        # 2. API request logs (aggregated per service & timestamp)
        api_buckets: dict[tuple[str, datetime], dict[str, float]] = defaultdict(
            lambda: {"reqs": 0.0, "weighted_latency": 0.0, "errors": 0.0, "retries": 0.0}
        )
        api_rows = session.execute(
            select(ApiRequestLog)
            .where(ApiRequestLog.simulation_run_id == simulation_run_id)
            .order_by(ApiRequestLog.timestamp)
        ).scalars()
        for row in api_rows:
            b = api_buckets[(row.service_name, row.timestamp)]
            b["reqs"] += row.request_count
            b["weighted_latency"] += row.latency_ms * row.request_count
            b["retries"] += row.retry_count
            if row.status_code >= 400:
                b["errors"] += row.request_count

        for (svc, ts), b in sorted(api_buckets.items(), key=lambda x: x[0][1]):
            reqs = max(1.0, b["reqs"])
            series_map[(svc, "api_request_volume")].append((ts, b["reqs"]))
            series_map[(svc, "api_latency_ms")].append((ts, b["weighted_latency"] / reqs))
            series_map[(svc, "api_error_rate")].append((ts, b["errors"] / reqs))
            series_map[(svc, "api_retry_rate")].append((ts, b["retries"] / reqs))

        # 3. Database query activity (attributed to caller_service)
        db_buckets: dict[tuple[str, datetime], dict[str, float]] = defaultdict(
            lambda: {"execs": 0.0, "duration": 0.0}
        )
        db_rows = session.execute(
            select(DatabaseQueryActivity)
            .where(DatabaseQueryActivity.simulation_run_id == simulation_run_id)
            .order_by(DatabaseQueryActivity.timestamp)
        ).scalars()
        for row in db_rows:
            b = db_buckets[(row.caller_service, row.timestamp)]
            b["execs"] += row.execution_count
            b["duration"] += row.total_duration_ms

        for (svc, ts), b in sorted(db_buckets.items(), key=lambda x: x[0][1]):
            execs = max(1.0, b["execs"])
            series_map[(svc, "db_query_executions")].append((ts, b["execs"]))
            series_map[(svc, "db_query_duration_ms")].append((ts, b["duration"] / execs))

        # 4. Cloud cost records (hourly total per service)
        cost_buckets: dict[tuple[str, datetime], float] = defaultdict(float)
        cost_rows = session.execute(
            select(CloudCostRecord)
            .where(CloudCostRecord.simulation_run_id == simulation_run_id)
            .order_by(CloudCostRecord.timestamp)
        ).scalars()
        for row in cost_rows:
            cost_buckets[(row.service_name, row.timestamp)] += float(row.cost_usd)

        for (svc, ts), total_cost in sorted(cost_buckets.items(), key=lambda x: x[0][1]):
            series_map[(svc, "hourly_cost_usd")].append((ts, total_cost))

        return series_map

    def run(self, session: Session, simulation_run_id: uuid.UUID) -> DetectionSummary:
        """Execute statistical anomaly detection and persist incidents & evidence."""
        sim_run = session.get(SimulationRun, simulation_run_id)
        if sim_run is None:
            raise ValueError(f"SimulationRun {simulation_run_id} not found")

        if self.config.replace_existing:
            session.execute(
                delete(DetectionRun).where(DetectionRun.simulation_run_id == simulation_run_id)
            )
            session.flush()

        series_map = self._collect_series(session, simulation_run_id)

        all_anomalies: list[AnomalyPoint] = []
        for (service_name, metric_name), series in series_map.items():
            threshold_cfg = self.config.thresholds.get(metric_name)
            if threshold_cfg is None:
                continue
            anomalies = detect_series_anomalies(service_name, series, threshold_cfg)
            all_anomalies.extend(anomalies)

        clustered = _cluster_service_anomalies(
            all_anomalies, cooldown_minutes=self.config.duplicate_cooldown_minutes
        )
        correlated = _correlate_shared_infra(
            clustered, correlation_window_minutes=self.config.correlation_window_minutes
        )

        detection_run = DetectionRun(
            simulation_run_id=simulation_run_id,
            status="completed",
            config_snapshot=self.config.to_dict(),
            incidents_detected=len(correlated),
            evidence_count=len(all_anomalies),
        )
        session.add(detection_run)
        session.flush()

        for service_name, points in correlated:
            points.sort(key=lambda p: p.timestamp)
            title, trigger_reason = _build_title_and_reason(service_name, points)
            incident = DetectedIncident(
                detection_run_id=detection_run.id,
                simulation_run_id=simulation_run_id,
                service_name=service_name,
                severity=_classify_severity(points),
                status="open",
                start_time=min(p.timestamp for p in points),
                end_time=max(p.timestamp for p in points),
                peak_z_score=round(max(abs(p.z_score) for p in points), 3),
                correlated_metrics_count=len({p.metric_name for p in points}),
                title=title,
                trigger_reason=trigger_reason,
            )
            session.add(incident)
            session.flush()

            evidence_rows = [
                {
                    "incident_id": incident.id,
                    "simulation_run_id": simulation_run_id,
                    "timestamp": pt.timestamp,
                    "service_name": pt.service_name,
                    "metric_name": pt.metric_name,
                    "metric_category": pt.metric_category,
                    "baseline_median": pt.baseline_median,
                    "baseline_mad": pt.baseline_mad,
                    "observed_value": pt.observed_value,
                    "z_score": pt.z_score,
                    "pct_change": pt.pct_change,
                    "explanation": pt.explanation,
                }
                for pt in points
            ]
            session.bulk_insert_mappings(AnomalyEvidence, evidence_rows)

        session.commit()
        logger.info(
            "Detection run %s completed for simulation %s: %d incidents, %d evidence points",
            detection_run.id,
            simulation_run_id,
            len(correlated),
            len(all_anomalies),
        )
        return DetectionSummary(
            detection_run_id=detection_run.id,
            simulation_run_id=simulation_run_id,
            incidents_detected=len(correlated),
            evidence_count=len(all_anomalies),
        )

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    ApiRequestLog,
    CloudCostRecord,
    DatabaseQueryActivity,
    DeploymentRecord,
    DeveloperCommit,
    GroundTruthIncident,
    InfrastructureMetric,
    Investigation,
    InvestigationReport,
)

TABLE_MODEL_MAP = {
    "infrastructure_metrics": InfrastructureMetric,
    "cloud_cost_records": CloudCostRecord,
    "api_request_logs": ApiRequestLog,
    "database_query_activity": DatabaseQueryActivity,
    "deployment_records": DeploymentRecord,
    "developer_commits": DeveloperCommit,
}

SCENARIO_KEYWORDS: dict[str, tuple[str, ...]] = {
    "missing_cache_config": ("cache", "ttl", "redis", "hit"),
    "excessive_retry_behavior": ("retry", "retries", "backoff"),
    "runaway_background_job": ("job", "batch", "reconcil", "cursor", "scan", "worker"),
    "gradual_memory_growth": ("memory", "leak", "retention", "heap", "rss"),
    "abnormal_incoming_traffic": ("traffic", "burst", "spike", "external", "request"),
}


@dataclass(frozen=True)
class InvestigationQualityReport:
    simulation_run_id: uuid.UUID
    total_investigations: int
    completed_investigations: int
    completion_rate: float
    service_identification_accuracy: float
    root_cause_accuracy: float
    evidence_traceability_rate: float
    unsupported_claim_rate: float
    mean_investigation_latency_ms: float | None


def _record_exists(session: Session, source_ref: str) -> bool:
    if ":" not in source_ref:
        return False
    table_name, raw_id = source_ref.split(":", 1)
    model = TABLE_MODEL_MAP.get(table_name)
    if model is None:
        return False
    try:
        record_id = int(raw_id)
    except ValueError:
        return False
    return session.get(model, record_id) is not None


def evaluate_investigation_quality(
    session: Session,
    simulation_run_id: uuid.UUID,
    overlap_tolerance_minutes: float = 30.0,
) -> InvestigationQualityReport:
    """Offline evaluation of investigation reports against hidden ground truth."""
    investigations = session.execute(
        select(Investigation).where(Investigation.simulation_run_id == simulation_run_id)
    ).scalars().all()

    reports = session.execute(
        select(InvestigationReport)
        .join(Investigation, InvestigationReport.investigation_id == Investigation.id)
        .where(Investigation.simulation_run_id == simulation_run_id)
    ).scalars().all()

    ground_truth = session.execute(
        select(GroundTruthIncident).where(
            GroundTruthIncident.simulation_run_id == simulation_run_id
        )
    ).scalars().all()

    total_inv = len(investigations)
    completed_inv = sum(
        1 for inv in investigations if inv.status in ("completed", "insufficient_evidence")
    )
    completion_rate = round(completed_inv / total_inv, 4) if total_inv > 0 else 0.0

    latencies_ms = [
        (inv.completed_at - inv.created_at).total_seconds() * 1000.0
        for inv in investigations
        if inv.completed_at is not None
    ]
    mean_latency = round(sum(latencies_ms) / len(latencies_ms), 2) if latencies_ms else None

    tol = timedelta(minutes=overlap_tolerance_minutes)
    service_matches = 0
    root_cause_matches = 0
    matched_reports = 0

    total_refs = 0
    valid_refs = 0
    total_claims = 0
    unsupported_claims = 0

    for rep in reports:
        for ref in rep.evidence_source_ids:
            total_refs += 1
            if _record_exists(session, ref):
                valid_refs += 1

        struct = rep.structured_report or {}
        for fact in struct.get("facts", []):
            total_claims += 1
            if not fact.get("evidence_source_ids"):
                unsupported_claims += 1
        for hyp in struct.get("hypotheses", []):
            if hyp.get("is_supported"):
                total_claims += 1
                if not hyp.get("supporting_source_ids"):
                    unsupported_claims += 1

        # Match to ground truth by time overlap
        for gt in ground_truth:
            if rep.incident_start_time <= (gt.end_time + tol) and (
                rep.incident_start_time + timedelta(hours=1)
            ) >= (gt.start_time - tol):
                matched_reports += 1
                if rep.affected_service == gt.affected_service:
                    service_matches += 1
                keywords = SCENARIO_KEYWORDS.get(gt.scenario_type, ())
                lowered_cause = rep.likely_root_cause.lower()
                if any(kw in lowered_cause for kw in keywords):
                    root_cause_matches += 1
                break

    svc_acc = round(service_matches / matched_reports, 4) if matched_reports > 0 else 0.0
    rc_acc = round(root_cause_matches / matched_reports, 4) if matched_reports > 0 else 0.0
    trace_rate = round(valid_refs / total_refs, 4) if total_refs > 0 else 1.0
    unsupported_rate = round(unsupported_claims / total_claims, 4) if total_claims > 0 else 0.0

    return InvestigationQualityReport(
        simulation_run_id=simulation_run_id,
        total_investigations=total_inv,
        completed_investigations=completed_inv,
        completion_rate=completion_rate,
        service_identification_accuracy=svc_acc,
        root_cause_accuracy=rc_acc,
        evidence_traceability_rate=trace_rate,
        unsupported_claim_rate=unsupported_rate,
        mean_investigation_latency_ms=mean_latency,
    )

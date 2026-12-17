import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import Session

from app.core.auth import AuthenticatedPrincipal, require_permission
from app.core.permissions import DASHBOARD_READ
from app.db.models import (
    ApiRequestLog,
    CloudCostRecord,
    DeploymentRecord,
    DetectedIncident,
    DeveloperCommit,
    InfrastructureMetric,
    InvestigationReport,
    RemediationProposal,
    SimulationRun,
)
from app.db.session import get_db

router = APIRouter(prefix="/telemetry", tags=["telemetry"])


class SimulationRunOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    seed: int
    is_control: bool
    data_source_type: str = "synthetic"
    source_dataset_name: str | None = None
    start_time: datetime
    end_time: datetime
    interval_minutes: int
    pricing_assumptions: dict[str, Any]
    created_at: datetime


class ServiceHealthRow(BaseModel):
    service_name: str
    resource_type: str
    status: str
    cpu_utilization_pct: float
    memory_utilization_pct: float
    request_volume: int
    error_rate: float
    hourly_cost_usd: float


class CostPoint(BaseModel):
    timestamp: datetime
    total_cost_usd: float


class TrafficPoint(BaseModel):
    timestamp: datetime
    request_count: int
    error_rate: float


class ComputePoint(BaseModel):
    timestamp: datetime
    avg_cpu_pct: float
    avg_memory_pct: float


class OverviewResponse(BaseModel):
    simulation_run_id: uuid.UUID | None
    run_name: str | None
    total_cost_usd: float
    current_hourly_spend_usd: float
    estimated_daily_spend_usd: float
    active_incidents: int
    critical_incidents: int
    pending_remediation_approvals: int
    services_healthy: int
    services_degraded: int
    service_health: list[ServiceHealthRow]
    cost_series: list[CostPoint]
    traffic_series: list[TrafficPoint]
    compute_series: list[ComputePoint]


class ServiceCostBreakdown(BaseModel):
    service_name: str
    service_category: str
    total_cost_usd: float
    avg_hourly_cost_usd: float
    share_pct: float


class IncidentCostItem(BaseModel):
    incident_id: uuid.UUID
    service_name: str
    severity: str
    start_time: datetime
    end_time: datetime
    estimated_additional_cost_usd: float


class CostIntelligenceResponse(BaseModel):
    simulation_run_id: uuid.UUID | None
    total_cost_usd: float
    daily_cost_usd: float
    hourly_cost_usd: float
    estimated_monthly_projection_usd: float
    incident_additional_cost_usd: float
    pricing_assumptions: dict[str, Any]
    cost_over_time: list[CostPoint]
    service_breakdown: list[ServiceCostBreakdown]
    incident_costs: list[IncidentCostItem]


class RelatedIncidentSummary(BaseModel):
    id: uuid.UUID
    service_name: str
    severity: str
    status: str
    start_time: datetime
    end_time: datetime
    title: str


class DeploymentDetailOut(BaseModel):
    id: int
    deployment_id: str
    service_name: str
    version: str
    commit_sha: str
    deployed_by: str
    environment: str
    status: str
    deployed_at: datetime
    commit_message: str | None
    commit_author: str | None
    files_changed: int | None
    lines_added: int | None
    lines_deleted: int | None
    committed_at: datetime | None
    temporally_nearby_incidents: list[RelatedIncidentSummary]


def _resolve_run(session: Session, simulation_run_id: uuid.UUID | None) -> SimulationRun | None:
    if simulation_run_id is not None:
        run = session.get(SimulationRun, simulation_run_id)
        if run is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"SimulationRun {simulation_run_id} not found.",
            )
        return run
    return session.execute(
        select(SimulationRun).order_by(SimulationRun.created_at.desc()).limit(1)
    ).scalars().first()


@router.get(
    "/runs",
    response_model=list[SimulationRunOut],
    summary="List available simulation runs",
)
def list_simulation_runs(
    limit: int = Query(default=20, ge=1, le=100),
    db: Session = Depends(get_db),
    principal: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[SimulationRunOut]:
    stmt = select(SimulationRun).order_by(SimulationRun.created_at.desc())
    if "admin" not in principal.roles and principal.user_id is not None:
        stmt = stmt.where(
            or_(
                SimulationRun.owner_user_id == principal.user_id,
                SimulationRun.owner_user_id.is_(None),
            )
        )
    rows = db.execute(stmt.limit(limit)).scalars().all()
    return [SimulationRunOut.model_validate(r) for r in rows]


@router.get(
    "/overview",
    response_model=OverviewResponse,
    summary="Aggregated operational overview metrics, charts, and service health",
)
def get_overview(
    simulation_run_id: uuid.UUID | None = Query(default=None),
    hours: int | None = Query(default=None, ge=1, le=720),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> OverviewResponse:
    run = _resolve_run(db, simulation_run_id)
    if run is None:
        return OverviewResponse(
            simulation_run_id=None,
            run_name=None,
            total_cost_usd=0.0,
            current_hourly_spend_usd=0.0,
            estimated_daily_spend_usd=0.0,
            active_incidents=0,
            critical_incidents=0,
            pending_remediation_approvals=0,
            services_healthy=0,
            services_degraded=0,
            service_health=[],
            cost_series=[],
            traffic_series=[],
            compute_series=[],
        )

    window_start = (run.end_time - timedelta(hours=hours)) if hours else run.start_time

    # Costs (aggregated in SQL instead of hydrating all ORM objects)
    cost_agg_rows = db.execute(
        select(
            CloudCostRecord.timestamp,
            CloudCostRecord.service_name,
            func.sum(CloudCostRecord.cost_usd),
        )
        .where(
            CloudCostRecord.simulation_run_id == run.id,
            CloudCostRecord.timestamp >= window_start,
        )
        .group_by(CloudCostRecord.timestamp, CloudCostRecord.service_name)
        .order_by(CloudCostRecord.timestamp.asc())
    ).all()

    hourly_cost_map: dict[datetime, float] = defaultdict(float)
    latest_service_cost: dict[tuple[str, datetime], float] = defaultdict(float)
    for ts, svc_name, sum_cost in cost_agg_rows:
        val = float(sum_cost or 0.0)
        hourly_cost_map[ts] += val
        latest_service_cost[(svc_name, ts)] += val

    cost_series = [
        CostPoint(timestamp=ts, total_cost_usd=round(val, 4))
        for ts, val in sorted(hourly_cost_map.items())
    ]
    total_cost = round(sum(hourly_cost_map.values()), 2)
    current_hourly = round(cost_series[-1].total_cost_usd, 4) if cost_series else 0.0
    num_hours = max(1, len(hourly_cost_map))
    estimated_daily = round((total_cost / num_hours) * 24.0, 2) if cost_series else 0.0
    latest_cost_ts = cost_series[-1].timestamp if cost_series else None

    # Incidents & Pending approvals (select only needed columns + SQL count)
    open_incidents = db.execute(
        select(DetectedIncident.service_name, DetectedIncident.severity).where(
            DetectedIncident.simulation_run_id == run.id,
            DetectedIncident.status != "resolved",
        )
    ).all()
    active_count = len(open_incidents)
    critical_count = sum(1 for _, sev in open_incidents if sev == "critical")
    open_by_service: dict[str, list[str]] = defaultdict(list)
    for svc_name, sev in open_incidents:
        open_by_service[svc_name].append(sev)

    pending_approvals = int(
        db.execute(
            select(func.count(RemediationProposal.id)).where(
                RemediationProposal.simulation_run_id == run.id,
                RemediationProposal.status == "pending_approval",
            )
        ).scalar_one()
        or 0
    )

    # Infrastructure metrics (scalar tuple projection, no ORM hydration)
    metric_rows = db.execute(
        select(
            InfrastructureMetric.timestamp,
            InfrastructureMetric.service_name,
            InfrastructureMetric.resource_type,
            InfrastructureMetric.cpu_utilization_pct,
            InfrastructureMetric.memory_utilization_pct,
        )
        .where(
            InfrastructureMetric.simulation_run_id == run.id,
            InfrastructureMetric.timestamp >= window_start,
        )
        .order_by(InfrastructureMetric.timestamp.asc())
    ).all()

    compute_hourly_sum: dict[datetime, list[float]] = defaultdict(lambda: [0.0, 0.0, 0.0])
    latest_metric_by_svc: dict[str, tuple[str, float, float]] = {}
    for ts, svc_name, resource_type, cpu_pct, mem_pct in metric_rows:
        hour_ts = ts.replace(minute=0, second=0, microsecond=0)
        bucket = compute_hourly_sum[hour_ts]
        bucket[0] += cpu_pct
        bucket[1] += mem_pct
        bucket[2] += 1.0
        latest_metric_by_svc[svc_name] = (resource_type, cpu_pct, mem_pct)

    compute_series = [
        ComputePoint(
            timestamp=ts,
            avg_cpu_pct=round(vals[0] / vals[2], 2),
            avg_memory_pct=round(vals[1] / vals[2], 2),
        )
        for ts, vals in sorted(compute_hourly_sum.items())
    ]

    # API request logs (aggregated in SQL by service and timestamp)
    api_agg_rows = db.execute(
        select(
            ApiRequestLog.timestamp,
            ApiRequestLog.service_name,
            func.sum(ApiRequestLog.request_count),
            func.sum(
                case(
                    (ApiRequestLog.status_code >= 400, ApiRequestLog.request_count),
                    else_=0,
                )
            ),
        )
        .where(
            ApiRequestLog.simulation_run_id == run.id,
            ApiRequestLog.timestamp >= window_start,
        )
        .group_by(ApiRequestLog.timestamp, ApiRequestLog.service_name)
        .order_by(ApiRequestLog.timestamp.asc())
    ).all()

    traffic_hourly: dict[datetime, list[int]] = defaultdict(lambda: [0, 0])  # [reqs, errs]
    svc_latest_api: dict[str, tuple[int, int]] = {}
    for ts, svc_name, req_sum, err_sum in api_agg_rows:
        reqs = int(req_sum or 0)
        errs = int(err_sum or 0)
        hour_ts = ts.replace(minute=0, second=0, microsecond=0)
        traffic_hourly[hour_ts][0] += reqs
        traffic_hourly[hour_ts][1] += errs
        svc_latest_api[svc_name] = (reqs, errs)

    traffic_series = [
        TrafficPoint(
            timestamp=ts,
            request_count=vals[0],
            error_rate=round(vals[1] / vals[0], 4) if vals[0] > 0 else 0.0,
        )
        for ts, vals in sorted(traffic_hourly.items())
    ]

    service_health: list[ServiceHealthRow] = []
    for svc_name in sorted(latest_metric_by_svc.keys()):
        resource_type, cpu_pct, mem_pct = latest_metric_by_svc[svc_name]
        reqs, errs = svc_latest_api.get(svc_name, (0, 0))
        err_rate = round(errs / reqs, 4) if reqs > 0 else 0.0
        svc_cost = (
            round(latest_service_cost.get((svc_name, latest_cost_ts), 0.0), 4)
            if latest_cost_ts
            else 0.0
        )

        svc_sevs = open_by_service.get(svc_name, [])
        if "critical" in svc_sevs:
            svc_status = "critical"
        elif svc_sevs:
            svc_status = "warning"
        else:
            svc_status = "healthy"

        service_health.append(
            ServiceHealthRow(
                service_name=svc_name,
                resource_type=resource_type,
                status=svc_status,
                cpu_utilization_pct=cpu_pct,
                memory_utilization_pct=mem_pct,
                request_volume=reqs,
                error_rate=err_rate,
                hourly_cost_usd=svc_cost,
            )
        )

    degraded_count = sum(1 for s in service_health if s.status != "healthy")
    healthy_count = len(service_health) - degraded_count

    return OverviewResponse(
        simulation_run_id=run.id,
        run_name=run.name,
        total_cost_usd=total_cost,
        current_hourly_spend_usd=current_hourly,
        estimated_daily_spend_usd=estimated_daily,
        active_incidents=active_count,
        critical_incidents=critical_count,
        pending_remediation_approvals=pending_approvals,
        services_healthy=healthy_count,
        services_degraded=degraded_count,
        service_health=service_health,
        cost_series=cost_series,
        traffic_series=traffic_series,
        compute_series=compute_series,
    )


@router.get(
    "/costs",
    response_model=CostIntelligenceResponse,
    summary="Cost intelligence breakdown, trends, projections, and pricing assumptions",
)
def get_cost_intelligence(
    simulation_run_id: uuid.UUID | None = Query(default=None),
    hours: int | None = Query(default=None, ge=1, le=720),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> CostIntelligenceResponse:
    run = _resolve_run(db, simulation_run_id)
    if run is None:
        return CostIntelligenceResponse(
            simulation_run_id=None,
            total_cost_usd=0.0,
            daily_cost_usd=0.0,
            hourly_cost_usd=0.0,
            estimated_monthly_projection_usd=0.0,
            incident_additional_cost_usd=0.0,
            pricing_assumptions={},
            cost_over_time=[],
            service_breakdown=[],
            incident_costs=[],
        )

    window_start = (run.end_time - timedelta(hours=hours)) if hours else run.start_time
    cost_agg_rows = db.execute(
        select(
            CloudCostRecord.timestamp,
            CloudCostRecord.service_name,
            CloudCostRecord.service_category,
            func.sum(CloudCostRecord.cost_usd),
        )
        .where(
            CloudCostRecord.simulation_run_id == run.id,
            CloudCostRecord.timestamp >= window_start,
        )
        .group_by(
            CloudCostRecord.timestamp,
            CloudCostRecord.service_name,
            CloudCostRecord.service_category,
        )
        .order_by(CloudCostRecord.timestamp.asc())
    ).all()

    hourly_map: dict[datetime, float] = defaultdict(float)
    svc_cat_totals: dict[tuple[str, str], float] = defaultdict(float)
    for ts, svc_name, svc_cat, sum_cost in cost_agg_rows:
        val = float(sum_cost or 0.0)
        hourly_map[ts] += val
        svc_cat_totals[(svc_name, svc_cat)] += val

    total_cost = round(sum(hourly_map.values()), 2)
    num_hours = max(1, len(hourly_map))
    hourly_avg = round(total_cost / num_hours, 4) if hourly_map else 0.0
    daily_avg = round(hourly_avg * 24.0, 2)
    monthly_proj = round(daily_avg * 30.0, 2)

    cost_over_time = [
        CostPoint(timestamp=ts, total_cost_usd=round(val, 4))
        for ts, val in sorted(hourly_map.items())
    ]

    service_breakdown = [
        ServiceCostBreakdown(
            service_name=svc,
            service_category=cat,
            total_cost_usd=round(tot, 2),
            avg_hourly_cost_usd=round(tot / num_hours, 4),
            share_pct=round((tot / total_cost) * 100.0, 2) if total_cost > 0 else 0.0,
        )
        for (svc, cat), tot in sorted(
            svc_cat_totals.items(), key=lambda item: item[1], reverse=True
        )
    ]

    incidents = db.execute(
        select(DetectedIncident)
        .where(DetectedIncident.simulation_run_id == run.id)
        .order_by(DetectedIncident.start_time.desc())
    ).scalars().all()
    reports = db.execute(
        select(InvestigationReport).where(
            InvestigationReport.incident_id.in_([i.id for i in incidents])
        )
    ).scalars().all() if incidents else []
    report_cost_by_inc = {r.incident_id: r.estimated_additional_cost_usd for r in reports}

    incident_costs = [
        IncidentCostItem(
            incident_id=i.id,
            service_name=i.service_name,
            severity=i.severity,
            start_time=i.start_time,
            end_time=i.end_time,
            estimated_additional_cost_usd=round(report_cost_by_inc.get(i.id, 0.0), 4),
        )
        for i in incidents
    ]
    incident_additional = round(sum(c.estimated_additional_cost_usd for c in incident_costs), 2)

    return CostIntelligenceResponse(
        simulation_run_id=run.id,
        total_cost_usd=total_cost,
        daily_cost_usd=daily_avg,
        hourly_cost_usd=hourly_avg,
        estimated_monthly_projection_usd=monthly_proj,
        incident_additional_cost_usd=incident_additional,
        pricing_assumptions=run.pricing_assumptions,
        cost_over_time=cost_over_time,
        service_breakdown=service_breakdown,
        incident_costs=incident_costs,
    )


@router.get(
    "/deployments",
    response_model=list[DeploymentDetailOut],
    summary="List deployments joined with commit metadata and temporally nearby incidents",
)
def list_deployments(
    simulation_run_id: uuid.UUID | None = Query(default=None),
    service_name: str | None = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
    _: AuthenticatedPrincipal = Depends(require_permission(DASHBOARD_READ)),
) -> list[DeploymentDetailOut]:
    run = _resolve_run(db, simulation_run_id)
    if run is None:
        return []

    stmt = (
        select(DeploymentRecord)
        .where(DeploymentRecord.simulation_run_id == run.id)
        .order_by(DeploymentRecord.deployed_at.desc())
    )
    if service_name:
        stmt = stmt.where(DeploymentRecord.service_name == service_name)
    deployments = db.execute(stmt.limit(limit).offset(offset)).scalars().all()
    if not deployments:
        return []

    shas = list({d.commit_sha for d in deployments})
    commits = db.execute(
        select(DeveloperCommit).where(
            DeveloperCommit.simulation_run_id == run.id,
            DeveloperCommit.commit_sha.in_(shas),
        )
    ).scalars().all()
    commits_by_sha = {c.commit_sha: c for c in commits}

    proximity = timedelta(hours=4)
    dep_services = list({d.service_name for d in deployments})
    min_dep_ts = min(d.deployed_at for d in deployments) - proximity
    max_dep_ts = max(d.deployed_at for d in deployments) + proximity
    incidents = db.execute(
        select(DetectedIncident).where(
            DetectedIncident.simulation_run_id == run.id,
            DetectedIncident.service_name.in_(dep_services),
            DetectedIncident.start_time >= min_dep_ts,
            DetectedIncident.start_time <= max_dep_ts,
        )
    ).scalars().all()

    results: list[DeploymentDetailOut] = []
    proximity = timedelta(hours=4)
    for dep in deployments:
        com = commits_by_sha.get(dep.commit_sha)
        nearby = [
            RelatedIncidentSummary(
                id=inc.id,
                service_name=inc.service_name,
                severity=inc.severity,
                status=inc.status,
                start_time=inc.start_time,
                end_time=inc.end_time,
                title=inc.title,
            )
            for inc in incidents
            if inc.service_name == dep.service_name
            and (dep.deployed_at - proximity) <= inc.start_time <= (dep.deployed_at + proximity)
        ]
        results.append(
            DeploymentDetailOut(
                id=dep.id,
                deployment_id=dep.deployment_id,
                service_name=dep.service_name,
                version=dep.version,
                commit_sha=dep.commit_sha,
                deployed_by=dep.deployed_by,
                environment=dep.environment,
                status=dep.status,
                deployed_at=dep.deployed_at,
                commit_message=com.message if com else None,
                commit_author=com.author if com else None,
                files_changed=com.files_changed if com else None,
                lines_added=com.lines_added if com else None,
                lines_deleted=com.lines_deleted if com else None,
                committed_at=com.committed_at if com else None,
                temporally_nearby_incidents=nearby,
            )
        )
    return results

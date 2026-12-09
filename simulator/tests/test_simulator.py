from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import IncidentConfig, ScenarioType, SimulationConfig, default_incident_suite
from app.db_bridge import ensure_backend_on_path
from app.generator import (
    generate_dataset,
    inspect_simulation_runs,
    persist_dataset,
    reset_simulation_data,
)

ensure_backend_on_path()

from app.db.base import Base  # noqa: E402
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


@pytest.fixture
def db_session() -> Session:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    with TestingSession() as session:
        yield session


def test_reproducibility_with_same_seed() -> None:
    cfg = SimulationConfig(
        name="repro-test",
        seed=12345,
        days=14,
        incidents=tuple(default_incident_suite()),
    )
    ds1 = generate_dataset(cfg)
    ds2 = generate_dataset(cfg)

    assert ds1.run_id == ds2.run_id
    assert ds1.infrastructure_metrics == ds2.infrastructure_metrics
    assert ds1.api_request_logs == ds2.api_request_logs
    assert ds1.database_query_activity == ds2.database_query_activity
    assert ds1.cloud_cost_records == ds2.cloud_cost_records
    assert ds1.developer_commits == ds2.developer_commits
    assert ds1.deployment_records == ds2.deployment_records
    assert ds1.ground_truth_incidents == ds2.ground_truth_incidents

    ds3 = generate_dataset(
        SimulationConfig(
            name="repro-test",
            seed=99999,
            days=14,
            incidents=tuple(default_incident_suite()),
        )
    )
    assert ds1.run_id != ds3.run_id


def test_normal_data_diurnal_pattern_and_control_dataset() -> None:
    cfg = SimulationConfig(
        name="control-14d",
        seed=77,
        days=14,
        is_control=True,
        incidents=(),
    )
    ds = generate_dataset(cfg)

    assert ds.ground_truth_incidents == []
    assert len(ds.infrastructure_metrics) == 1344 * 11
    assert len(ds.cloud_cost_records) > 0

    # Check diurnal pattern: afternoon (14:00-16:00 UTC) API gateway request volume > overnight (02:00-04:00 UTC)
    daytime_reqs = [
        r["request_count"]
        for r in ds.api_request_logs
        if r["service_name"] == "api-gateway" and 14 <= r["timestamp"].hour <= 16
    ]
    night_reqs = [
        r["request_count"]
        for r in ds.api_request_logs
        if r["service_name"] == "api-gateway" and 2 <= r["timestamp"].hour <= 4
    ]
    assert sum(daytime_reqs) / len(daytime_reqs) > sum(night_reqs) / len(night_reqs)


def test_data_consistency_costs_deployments_and_resource_types() -> None:
    cfg = SimulationConfig(
        name="consistency-test",
        seed=42,
        days=14,
        incidents=tuple(default_incident_suite()),
    )
    ds = generate_dataset(cfg)

    resource_types = {r["resource_type"] for r in ds.infrastructure_metrics}
    assert resource_types == {"api_service", "database", "compute", "storage", "background_job"}

    # Every cost record matches usage_quantity * unit_price_usd
    for cost in ds.cloud_cost_records[:200]:
        expected = (Decimal(str(cost["usage_quantity"])) * cost["unit_price_usd"]).quantize(
            Decimal("0.000001")
        )
        assert cost["cost_usd"] == expected

    # Every deployment references a valid commit in the same run
    commit_shas = {c["commit_sha"] for c in ds.developer_commits}
    assert len(commit_shas) >= 50  # Includes unrelated commits
    for dep in ds.deployment_records:
        assert dep["commit_sha"] in commit_shas


def test_timestamp_ordering() -> None:
    cfg = SimulationConfig(
        name="ordering-test",
        seed=42,
        days=3,
        incidents=(
            IncidentConfig(ScenarioType.MISSING_CACHE_CONFIG, start_offset_hours=12, duration_hours=6),
        ),
    )
    ds = generate_dataset(cfg)

    for rows, key in (
        (ds.infrastructure_metrics, "timestamp"),
        (ds.api_request_logs, "timestamp"),
        (ds.database_query_activity, "timestamp"),
        (ds.cloud_cost_records, "timestamp"),
        (ds.developer_commits, "committed_at"),
        (ds.deployment_records, "deployed_at"),
    ):
        timestamps = [r[key] for r in rows]
        assert timestamps == sorted(timestamps)


@pytest.mark.parametrize(
    "scenario_type",
    [
        ScenarioType.MISSING_CACHE_CONFIG,
        ScenarioType.EXCESSIVE_RETRY_BEHAVIOR,
        ScenarioType.RUNAWAY_BACKGROUND_JOB,
        ScenarioType.GRADUAL_MEMORY_GROWTH,
        ScenarioType.ABNORMAL_INCOMING_TRAFFIC,
    ],
)
def test_individual_incident_injection(scenario_type: ScenarioType) -> None:
    control = generate_dataset(SimulationConfig(name="ctrl", seed=101, days=3, is_control=True))
    inc_cfg = IncidentConfig(scenario_type=scenario_type, start_offset_hours=24.0, duration_hours=12.0)
    injected = generate_dataset(
        SimulationConfig(name="inc", seed=101, days=3, is_control=False, incidents=(inc_cfg,))
    )

    assert len(injected.ground_truth_incidents) == 1
    gt = injected.ground_truth_incidents[0]
    win_start: datetime = gt["start_time"]
    win_end: datetime = gt["end_time"]
    assert win_end - win_start == timedelta(hours=12)

    if scenario_type == ScenarioType.MISSING_CACHE_CONFIG:
        ctrl_hit = [
            r["cache_hit_rate_pct"]
            for r in control.infrastructure_metrics
            if r["service_name"] == "catalog-api" and win_start <= r["timestamp"] < win_end
        ]
        inc_hit = [
            r["cache_hit_rate_pct"]
            for r in injected.infrastructure_metrics
            if r["service_name"] == "catalog-api" and win_start <= r["timestamp"] < win_end
        ]
        assert sum(inc_hit) / len(inc_hit) < 20.0
        assert sum(ctrl_hit) / len(ctrl_hit) > 80.0

    elif scenario_type == ScenarioType.EXCESSIVE_RETRY_BEHAVIOR:
        inc_retries = sum(
            r["retry_count"]
            for r in injected.api_request_logs
            if r["service_name"] == "orders-api" and win_start <= r["timestamp"] < win_end
        )
        ctrl_retries = sum(
            r["retry_count"]
            for r in control.api_request_logs
            if r["service_name"] == "orders-api" and win_start <= r["timestamp"] < win_end
        )
        assert inc_retries > ctrl_retries + 1000

    elif scenario_type == ScenarioType.RUNAWAY_BACKGROUND_JOB:
        inc_cpu = [
            r["cpu_utilization_pct"]
            for r in injected.infrastructure_metrics
            if r["service_name"] == "billing-reconciler" and win_start <= r["timestamp"] < win_end
        ]
        assert min(inc_cpu) >= 85.0

    elif scenario_type == ScenarioType.GRADUAL_MEMORY_GROWTH:
        inc_mem = [
            r["memory_utilization_pct"]
            for r in injected.infrastructure_metrics
            if r["service_name"] == "checkout-api" and win_start <= r["timestamp"] < win_end
        ]
        assert inc_mem[-1] > inc_mem[0] + 25.0

    elif scenario_type == ScenarioType.ABNORMAL_INCOMING_TRAFFIC:
        inc_reqs = sum(
            r["request_count"]
            for r in injected.api_request_logs
            if r["service_name"] == "api-gateway" and win_start <= r["timestamp"] < win_end
        )
        ctrl_reqs = sum(
            r["request_count"]
            for r in control.api_request_logs
            if r["service_name"] == "api-gateway" and win_start <= r["timestamp"] < win_end
        )
        assert inc_reqs > ctrl_reqs * 3


def test_database_persistence_reset_and_ground_truth_isolation(db_session: Session) -> None:
    cfg = SimulationConfig(
        name="db-persist-test",
        seed=42,
        days=2,
        incidents=(
            IncidentConfig(ScenarioType.MISSING_CACHE_CONFIG, start_offset_hours=10, duration_hours=4),
        ),
    )
    ds = generate_dataset(cfg)
    run_id = persist_dataset(db_session, ds)

    assert db_session.scalar(select(func.count(SimulationRun.id))) == 1
    assert db_session.scalar(select(func.count(InfrastructureMetric.id))) == len(ds.infrastructure_metrics)
    assert db_session.scalar(select(func.count(ApiRequestLog.id))) == len(ds.api_request_logs)
    assert db_session.scalar(select(func.count(DatabaseQueryActivity.id))) == len(ds.database_query_activity)
    assert db_session.scalar(select(func.count(CloudCostRecord.id))) == len(ds.cloud_cost_records)
    assert db_session.scalar(select(func.count(DeveloperCommit.id))) == len(ds.developer_commits)
    assert db_session.scalar(select(func.count(DeploymentRecord.id))) == len(ds.deployment_records)
    assert db_session.scalar(select(func.count(GroundTruthIncident.id))) == 1

    # Ground-truth isolation: default inspect must NOT expose ground_truth_incidents
    public_summary = inspect_simulation_runs(db_session, include_ground_truth=False)
    assert len(public_summary) == 1
    assert "ground_truth_incidents" not in public_summary[0]

    # Investigation tables must not contain scenario_type or root_cause columns
    for model in (
        SimulationRun,
        InfrastructureMetric,
        ApiRequestLog,
        DatabaseQueryActivity,
        CloudCostRecord,
        DeveloperCommit,
        DeploymentRecord,
    ):
        col_names = {c.name for c in model.__table__.columns}
        assert "scenario_type" not in col_names
        assert "root_cause_summary" not in col_names
        assert "is_incident" not in col_names

    # Commit messages must not leak ground-truth keywords
    for commit in ds.developer_commits:
        lowered = commit["message"].lower()
        assert "injected" not in lowered
        assert "ground_truth" not in lowered

    # Reset deletes the run and cascades all child rows
    deleted = reset_simulation_data(db_session, run_id)
    assert deleted == 1
    assert db_session.scalar(select(func.count(SimulationRun.id))) == 0
    assert db_session.scalar(select(func.count(GroundTruthIncident.id))) == 0

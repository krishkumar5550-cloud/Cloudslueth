"""Benchmark script to audit the anomaly detection engine against normal and incident datasets."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db.base import Base
from app.db.models import DetectedIncident
from app.detection.engine import AnomalyDetectionEngine
from app.detection.evaluation import evaluate_detection

import app as backend_app

SIMULATOR_DIR = Path(__file__).resolve().parents[3] / "simulator"
SIMULATOR_APP_DIR = str(SIMULATOR_DIR / "app")
if SIMULATOR_APP_DIR not in backend_app.__path__:
    backend_app.__path__.append(SIMULATOR_APP_DIR)

from app.config import IncidentConfig, ScenarioType, SimulationConfig, default_incident_suite  # noqa: E402
from app.generator import generate_dataset, persist_dataset  # noqa: E402


def run_benchmark() -> dict:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(engine)
    SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    configs = [
        SimulationConfig(name="control-14d", seed=42, days=14, is_control=True),
        *[
            SimulationConfig(
                name=f"single-{s.value}",
                seed=101 + idx,
                days=4,
                incidents=(IncidentConfig(scenario_type=s, start_offset_hours=36.0, duration_hours=12.0),),
            )
            for idx, s in enumerate(ScenarioType)
        
        ],
        SimulationConfig(
            name="mixed-14d",
            seed=202,
            days=14,
            incidents=tuple(default_incident_suite()),
        ),
    ]

    results = []
    with SessionLocal() as session:
        for cfg in configs:
            ds = generate_dataset(cfg)
            run_id = persist_dataset(session, ds)
            AnomalyDetectionEngine().run(session, run_id)
            report = evaluate_detection(session, run_id)
            incidents = session.execute(
                select(DetectedIncident)
                .where(DetectedIncident.simulation_run_id == run_id)
                .order_by(DetectedIncident.start_time)
            ).scalars().all()
            results.append(
                {
                    "dataset": cfg.name,
                    "detected_incidents": [
                        {
                            "service": inc.service_name,
                            "severity": inc.severity,
                            "start_time": inc.start_time.isoformat(),
                            "end_time": inc.end_time.isoformat(),
                            "trigger_reason": inc.trigger_reason,
                        }
                        for inc in incidents
                    ],
                    "matched_scenarios": report.matched_scenarios,
                    "missed_scenarios": report.missed_scenarios,
                    "false_positives": report.false_positives,
                    "precision": report.precision,
                    "recall": report.recall,
                    "f1": report.f1,
                    "false_positive_rate": report.false_positive_rate,
                    "mean_detection_latency_minutes": report.mean_detection_latency_minutes,
                    "per_scenario_latency_minutes": report.per_scenario_latency_minutes,
                }
            )
    return {"benchmark_results": results}


if __name__ == "__main__":
    print(json.dumps(run_benchmark(), indent=2))

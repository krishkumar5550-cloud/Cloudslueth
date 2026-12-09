from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import DetectedIncident, GroundTruthIncident, SimulationRun


@dataclass(frozen=True)
class EvaluationReport:
    """Evaluation metrics comparing detected incidents against hidden ground truth."""

    simulation_run_id: uuid.UUID
    true_positives: int
    false_positives: int
    false_negatives: int
    precision: float
    recall: float
    f1: float
    false_positive_rate: float
    mean_detection_latency_minutes: float | None
    per_scenario_latency_minutes: dict[str, float]
    matched_scenarios: list[str]
    missed_scenarios: list[str]


def _windows_overlap(
    a_start,
    a_end,
    b_start,
    b_end,
    tolerance: timedelta,
) -> bool:
    return a_start <= (b_end + tolerance) and a_end >= (b_start - tolerance)


def evaluate_detection(
    session: Session,
    simulation_run_id: uuid.UUID,
    overlap_tolerance_minutes: float = 30.0,
) -> EvaluationReport:
    """Evaluate DetectedIncident rows against hidden GroundTruthIncident labels.

    This function is strictly for offline/benchmark evaluation and must never be
    called by the anomaly detection engine or investigation agents.
    """
    sim_run = session.get(SimulationRun, simulation_run_id)
    if sim_run is None:
        raise ValueError(f"SimulationRun {simulation_run_id} not found")

    detected = session.execute(
        select(DetectedIncident)
        .where(DetectedIncident.simulation_run_id == simulation_run_id)
        .order_by(DetectedIncident.start_time)
    ).scalars().all()

    ground_truth = session.execute(
        select(GroundTruthIncident)
        .where(GroundTruthIncident.simulation_run_id == simulation_run_id)
        .order_by(GroundTruthIncident.start_time)
    ).scalars().all()

    tolerance = timedelta(minutes=overlap_tolerance_minutes)
    matched_gt_indices: set[int] = set()
    matched_det_indices: set[int] = set()
    matched_scenarios: list[str] = []
    per_scenario_latency: dict[str, float] = {}

    for det_idx, det in enumerate(detected):
        for gt_idx, gt in enumerate(ground_truth):
            if gt_idx in matched_gt_indices:
                continue
            if det.service_name == gt.affected_service and _windows_overlap(
                det.start_time, det.end_time, gt.start_time, gt.end_time, tolerance
            ):
                matched_gt_indices.add(gt_idx)
                matched_det_indices.add(det_idx)
                matched_scenarios.append(gt.scenario_type)
                latency_min = round(
                    max(0.0, (det.start_time - gt.start_time).total_seconds() / 60.0), 2
                )
                per_scenario_latency[gt.scenario_type] = latency_min
                break

    tp = len(matched_gt_indices)
    fp = len(detected) - len(matched_det_indices)
    fn = len(ground_truth) - tp

    precision = tp / (tp + fp) if (tp + fp) > 0 else (1.0 if len(ground_truth) == 0 else 0.0)
    recall = tp / (tp + fn) if (tp + fn) > 0 else (1.0 if len(ground_truth) == 0 else 0.0)
    f1 = (2 * precision * recall) / (precision + recall) if (precision + recall) > 0 else 0.0

    mean_latency = (
        round(sum(per_scenario_latency.values()) / len(per_scenario_latency), 2)
        if per_scenario_latency
        else None
    )

    # Bucket-level False Positive Rate across non-incident time buckets
    interval = timedelta(minutes=sim_run.interval_minutes)
    total_buckets = max(1, int((sim_run.end_time - sim_run.start_time) / interval))

    incident_bucket_indices: set[int] = set()
    for gt in ground_truth:
        start_idx = max(0, int((gt.start_time - sim_run.start_time) / interval))
        end_idx = min(total_buckets, int((gt.end_time - sim_run.start_time) / interval) + 1)
        incident_bucket_indices.update(range(start_idx, end_idx))

    fp_bucket_indices: set[int] = set()
    for det_idx, det in enumerate(detected):
        if det_idx in matched_det_indices:
            continue
        start_idx = max(0, int((det.start_time - sim_run.start_time) / interval))
        end_idx = min(total_buckets, int((det.end_time - sim_run.start_time) / interval) + 1)
        for b in range(start_idx, end_idx):
            if b not in incident_bucket_indices:
                fp_bucket_indices.add(b)

    non_incident_buckets = max(1, total_buckets - len(incident_bucket_indices))
    fpr = len(fp_bucket_indices) / non_incident_buckets

    missed_scenarios = [
        gt.scenario_type for idx, gt in enumerate(ground_truth) if idx not in matched_gt_indices
    ]

    return EvaluationReport(
        simulation_run_id=simulation_run_id,
        true_positives=tp,
        false_positives=fp,
        false_negatives=fn,
        precision=round(precision, 4),
        recall=round(recall, 4),
        f1=round(f1, 4),
        false_positive_rate=round(fpr, 4),
        mean_detection_latency_minutes=mean_latency,
        per_scenario_latency_minutes=per_scenario_latency,
        matched_scenarios=matched_scenarios,
        missed_scenarios=missed_scenarios,
    )

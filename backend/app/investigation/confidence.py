from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from app.investigation.tools import EvidenceRecord


def _ensure_utc(dt: datetime) -> datetime:
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt


INSUFFICIENT_EVIDENCE_MESSAGE = "Insufficient evidence to determine the root cause."


@dataclass(frozen=True)
class ConfidenceAssessment:
    level: Literal["high", "medium", "low", "insufficient"]
    score: float
    explanation: str


def assess_confidence(
    evidence_items: list[EvidenceRecord],
    incident_start_time: datetime,
    model_marked_insufficient: bool,
    conflicts_detected: bool,
    alternative_explanations_count: int,
    direct_hypothesis_supported: bool,
) -> ConfidenceAssessment:
    """Compute a deterministic, grounded confidence level from retrieved evidence."""
    if model_marked_insufficient or len(evidence_items) == 0:
        return ConfidenceAssessment(
            level="insufficient",
            score=0.15 if evidence_items else 0.0,
            explanation=(
                "Insufficient evidence retrieved or corroborated across telemetry sources "
                "to support a confident root-cause determination."
            ),
        )

    distinct_types = {item.evidence_type for item in evidence_items}
    distinct_tables = {item.source_table for item in evidence_items}

    score = 0.20
    reasons: list[str] = []

    # 1. Number of distinct evidence sources
    source_points = min(0.35, 0.10 * len(distinct_types))
    score += source_points
    reasons.append(f"{len(distinct_types)} distinct evidence type(s) across {len(distinct_tables)} table(s)")

    # 2. Timing alignment (e.g., deployment/commit within 60 minutes prior to incident start)
    start_utc = _ensure_utc(incident_start_time)
    recent_change = any(
        item.evidence_type in ("deployment", "commit")
        and (start_utc - timedelta(minutes=60)) <= _ensure_utc(item.timestamp) <= (start_utc + timedelta(minutes=15))
        for item in evidence_items
    )
    if recent_change:
        score += 0.20
        reasons.append("deployment/commit occurred within 60 minutes of incident onset")
    else:
        reasons.append("no deployment/commit found immediately preceding incident onset")

    # 3. Direct hypothesis support
    if direct_hypothesis_supported:
        score += 0.15
        reasons.append("retrieved records directly support the primary hypothesis")

    # 4. Consistency vs conflicting evidence
    if conflicts_detected:
        score -= 0.20
        reasons.append("conflicting signals observed across evidence sources (-0.20)")
    else:
        score += 0.10
        reasons.append("evidence is consistent across sources")

    # 5. Plausible alternative explanations reduce certainty slightly
    if alternative_explanations_count >= 2:
        score -= 0.10
        reasons.append(f"{alternative_explanations_count} alternative explanations remain plausible (-0.10)")

    score = round(max(0.0, min(1.0, score)), 3)

    if len(distinct_types) < 2 and not direct_hypothesis_supported:
        level: Literal["high", "medium", "low", "insufficient"] = "insufficient"
    elif score >= 0.75 and not conflicts_detected and len(distinct_types) >= 2:
        level = "high"
    elif score >= 0.45:
        level = "medium"
    else:
        level = "low"

    return ConfidenceAssessment(
        level=level,
        score=score,
        explanation="; ".join(reasons) + ".",
    )

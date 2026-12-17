from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field


class FactItem(BaseModel):
    """A factual observation directly supported by retrieved database records."""

    statement: str = Field(min_length=1)
    evidence_source_ids: list[str] = Field(default_factory=list)


class HypothesisItem(BaseModel):
    """A candidate explanation that requires further confirmation."""

    statement: str = Field(min_length=1)
    kind: Literal["primary", "alternative"] = "primary"
    is_supported: bool = False
    supporting_source_ids: list[str] = Field(default_factory=list)


class LLMInvestigationOutput(BaseModel):
    """Strict structured output schema expected from the LLM orchestrator."""

    observed_anomaly: str = Field(min_length=1)
    historical_baseline: str = Field(min_length=1)
    likely_root_cause: str = Field(min_length=1)
    insufficient_evidence: bool = False
    conflicts_detected: bool = False
    facts: list[FactItem] = Field(default_factory=list)
    hypotheses: list[HypothesisItem] = Field(default_factory=list)
    alternative_explanations: list[str] = Field(default_factory=list)
    recommended_next_step: str = Field(min_length=1)
    evidence_source_ids: list[str] = Field(default_factory=list)


class SupportingEvidenceSummary(BaseModel):
    source_ref: str
    evidence_type: str
    timestamp: datetime
    summary: str


class StructuredInvestigationReport(BaseModel):
    """Complete investigation report persisted and returned by the API."""

    incident_id: uuid.UUID
    affected_service: str
    incident_start_time: datetime
    detection_time: datetime
    observed_anomaly: str
    historical_baseline: str
    likely_root_cause: str
    facts: list[FactItem]
    hypotheses: list[HypothesisItem]
    supporting_evidence: list[SupportingEvidenceSummary]
    alternative_explanations: list[str]
    confidence_level: Literal["high", "medium", "low", "insufficient"]
    confidence_score: float
    confidence_explanation: str
    estimated_additional_cost_usd: float
    recommended_next_step: str
    evidence_source_ids: list[str]
    investigation_status: str
    metadata: dict[str, Any] = Field(default_factory=dict)

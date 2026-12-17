from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import (
    DetectedIncident,
    Investigation,
    InvestigationReport,
    RemediationAuditLog,
    RemediationProposal,
)
from app.remediation.actions import UnknownActionError, get_action_definition


class InvestigationNotFoundError(Exception):
    """Raised when the target Investigation does not exist."""


class ProposalNotEligibleError(Exception):
    """Raised when an investigation cannot safely produce a remediation proposal."""


class DuplicateProposalError(Exception):
    """Raised when a proposal already exists for the same investigation and action."""

    def __init__(self, existing_proposal_id: uuid.UUID) -> None:
        self.existing_proposal_id = existing_proposal_id
        super().__init__(f"Remediation proposal {existing_proposal_id} already exists.")


def _infer_action_type(
    service_name: str,
    likely_root_cause: str,
    observed_anomaly: str,
    recommended_next_step: str,
) -> str:
    text = f"{likely_root_cause} {observed_anomaly} {recommended_next_step}".lower()

    if any(k in text for k in ("cache", "ttl", "redis")):
        return "restore_cache_config"
    if any(k in text for k in ("retry", "retries", "backoff")):
        return "apply_retry_policy"
    if any(k in text for k in ("background", "reconcil", "batch cursor", "queue depth", "compactor")):
        return "pause_background_job"
    if any(k in text for k in ("memory", "leak", "heap", "rss")):
        return "restart_simulated_service"
    if any(k in text for k in ("traffic", "burst", "rate limit", "ddos", "external")):
        return "apply_rate_limiting"

    if service_name == "billing-reconciler":
        return "pause_background_job"
    if service_name == "api-gateway":
        return "apply_rate_limiting"

    raise ProposalNotEligibleError(
        "Unable to map investigation findings to an allowlisted remediation action."
    )


def create_proposal_from_investigation(
    session: Session,
    investigation_id: uuid.UUID,
    created_by: str = "cloudsleuth-proposal-engine",
    action_type_override: str | None = None,
    action_parameters_override: dict[str, Any] | None = None,
) -> RemediationProposal:
    """Create a pending-approval remediation proposal from a completed investigation report."""
    investigation = session.get(Investigation, investigation_id)
    if investigation is None:
        raise InvestigationNotFoundError(f"Investigation {investigation_id} not found.")

    if investigation.status != "completed":
        raise ProposalNotEligibleError(
            f"Cannot propose remediation for investigation with status='{investigation.status}'."
        )

    report = session.execute(
        select(InvestigationReport).where(
            InvestigationReport.investigation_id == investigation.id
        )
    ).scalars().first()
    if report is None:
        raise ProposalNotEligibleError(
            f"Investigation {investigation.id} has no persisted report."
        )

    incident = session.get(DetectedIncident, investigation.incident_id)
    if incident is None:
        raise ProposalNotEligibleError(f"Incident {investigation.incident_id} not found.")

    struct = report.structured_report or {}
    action_type = action_type_override or _infer_action_type(
        service_name=report.affected_service,
        likely_root_cause=report.likely_root_cause,
        observed_anomaly=str(struct.get("observed_anomaly", "")),
        recommended_next_step=report.recommended_next_step,
    )

    # Strictly validate action is allowlisted and parameters conform to Pydantic schema
    action_def = get_action_definition(action_type)
    raw_params = action_parameters_override or {}
    validated_params = action_def.params_schema.model_validate(raw_params).model_dump()

    idempotency_key = f"{investigation.id}:{action_type}"
    existing = session.execute(
        select(RemediationProposal).where(
            RemediationProposal.idempotency_key == idempotency_key
        )
    ).scalars().first()
    if existing is not None:
        raise DuplicateProposalError(existing.id)

    proposal = RemediationProposal(
        incident_id=incident.id,
        investigation_id=investigation.id,
        simulation_run_id=investigation.simulation_run_id,
        affected_service=report.affected_service,
        problem_description=str(struct.get("observed_anomaly") or incident.trigger_reason),
        action_type=action_def.action_type,
        action_parameters=validated_params,
        reason=report.likely_root_cause,
        supporting_evidence=list(report.evidence_source_ids),
        expected_result=action_def.expected_result,
        potential_risks=action_def.potential_risks,
        confidence_level=report.confidence_level,
        confidence_score=report.confidence_score,
        status="pending_approval",
        idempotency_key=idempotency_key,
    )
    session.add(proposal)
    session.flush()

    session.add(
        RemediationAuditLog(
            proposal_id=proposal.id,
            event_type="proposal_created",
            actor=created_by,
            details={
                "action_type": proposal.action_type,
                "action_parameters": validated_params,
                "investigation_id": str(investigation.id),
                "incident_id": str(incident.id),
            },
        )
    )
    session.commit()
    session.refresh(proposal)
    return proposal

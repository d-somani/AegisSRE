from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, Field


class EvidenceReference(BaseModel):
    item_id: UUID
    record: str


class Finding(BaseModel):
    rule: Literal["downstream_service_failure", "application_error", "latency_degradation",
                  "container_oom", "workload_unavailable"]
    service: str
    affected_services: list[str]
    explanation: str
    score: int
    strength: Literal["high", "medium", "low"]
    base_points: int = 50
    corroboration_points: int
    contradiction_points: int
    references: list[EvidenceReference]
    contradictions: list[str] = Field(default_factory=list)
    next_checks: list[str]


class DiagnosisReport(BaseModel):
    id: UUID
    incident_id: UUID
    evidence_bundle_id: UUID
    rules_version: str
    created_at: AwareDatetime
    window_start: AwareDatetime
    window_end: AwareDatetime
    collection_time: AwareDatetime
    outcome: Literal["probable", "ambiguous", "insufficient_evidence"]
    suspected_service: str | None = None
    affected_services: list[str]
    candidates: list[Finding]
    limitations: list[str]

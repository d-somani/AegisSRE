"""Planning contracts deliberately have no approved or executable state."""
from typing import Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class PlanRequest(StrictModel):
    pass


ServiceName = Literal["order-service", "payment-service"]
Risk = Literal["none", "low", "medium", "high"]
Rule = Literal["downstream_service_failure", "application_error", "latency_degradation",
               "container_oom", "workload_unavailable", "unsupported"]
Action = Literal["inspect_trace", "inspect_error_logs", "inspect_workload", "review_changes",
    "compare_latency_traffic", "inspect_pressure", "inspect_rollout", "gather_evidence",
    "review_memory_cause", "capture_snapshot", "review_resource_policy", "review_memory_proposal"]
Check = Literal["incident_active", "workload_identity", "desired_replicas", "current_resources",
    "node_headroom", "resource_policy", "rollout_feasible", "previous_snapshot",
    "bounded_memory_value", "future_approval"]
Reason = Literal["historical_only", "resolved_alert", "unknown_alert_state", "unsupported_target",
    "source_uncertain", "source_conflict", "unvalidated_evidence", "bounded_source",
    "linked_failure", "local_failure", "measured_latency", "verified_oom",
    "workload_history_unproven", "fresh_checks_required", "multiple_hypotheses",
    "incident_outside_window"]


class Target(StrictModel):
    namespace: Literal["aegis-apps"] = "aegis-apps"
    service: ServiceName
    workload_kind: Literal["Deployment"] = "Deployment"
    workload_name: ServiceName

    @model_validator(mode="after")
    def same_workload(self):
        if self.service != self.workload_name:
            raise ValueError("Target does not match workload mapping")
        return self


class Reference(StrictModel):
    candidate_id: str = Field(pattern=r"^c[1-3]$")
    item_id: UUID
    record: str = Field(max_length=160, pattern=r"^[A-Za-z0-9_/]+$")
    temporal_scope: Literal["historical"] = "historical"
    role: Literal["source", "ancestry_bridge"] = "source"


class SourceCandidate(StrictModel):
    candidate_id: str = Field(pattern=r"^c[1-3]$")
    rule: Rule
    service: ServiceName | None
    score: int = Field(ge=0, le=100)
    contradiction_count: int = Field(ge=0)
    unresolved_reference_count: int = Field(default=0, ge=0)
    references: list[Reference] = Field(max_length=32)


class Preconditions(StrictModel):
    code: Check
    description: str = Field(max_length=240)
    expected: Literal["confirmed", "captured", "resolved_with_bounds"] = "confirmed"
    state: Literal["unverified"] = "unverified"


class MemoryParameters(StrictModel):
    desired_memory_mib: None = None
    required_to_resolve: Literal[True] = True
    container_name: str = Field(min_length=1, max_length=63, pattern=r"^[a-z0-9][a-z0-9-]*$")


class Rollback(StrictModel):
    applicability: Literal["not_applicable", "requires_snapshot", "manual_only", "not_reversible"]
    prerequisites: list[Check] = Field(max_length=10)
    description: str = Field(max_length=300)


class Criterion(StrictModel):
    code: Literal["business_requests", "error_rate_percent", "p95_latency_ms", "ready_replicas", "new_oom_count"]
    target: Target
    comparison: Literal["at_least", "at_most", "less_than", "equals_desired_positive", "equals"]
    threshold: int | None = Field(default=None, ge=0, le=1000)
    observation_seconds: Literal[300] = 300
    timeout_seconds: Literal[600] = 600
    consecutive_observations: Literal[3] = 3
    required_conditions: list[Literal["fresh_baseline", "data_present", "business_traffic"]] = Field(max_length=3)
    state: Literal["unverified"] = "unverified"


class Step(StrictModel):
    step_id: str = Field(pattern=r"^s([1-9]|1[0-2])$")
    sequence: int = Field(ge=1, le=12)
    action_code: Action
    kind: Literal["read_only", "manual_review", "conditional_mutation"]
    target: Target | None
    rationale_code: Reason
    description: str = Field(max_length=300)
    references: list[Reference] = Field(max_length=32)
    preconditions: list[Preconditions] = Field(max_length=10)
    depends_on: list[str] = Field(max_length=11)
    risk: Risk
    requires_approval: bool
    executable: Literal[False] = False
    parameters: MemoryParameters | None = None
    rollback: Rollback
    verification: list[Criterion] = Field(max_length=10)

    @model_validator(mode="after")
    def safe_proposal(self):
        mutation = self.kind == "conditional_mutation"
        if mutation != self.requires_approval:
            raise ValueError("Approval requirement inconsistent")
        if mutation and (self.action_code != "review_memory_proposal" or self.risk != "high"
                or self.parameters is None or not self.verification
                or self.rollback.applicability != "requires_snapshot"):
            raise ValueError("Conditional proposal lacks safety requirements")
        if not mutation and self.parameters is not None:
            raise ValueError("Read-only step has mutation parameters")
        return self


class PlanBody(StrictModel):
    incident_id: UUID
    diagnosis_id: UUID
    evidence_bundle_id: UUID
    source_outcome: Literal["probable", "ambiguous", "insufficient_evidence"]
    source_rules_version: str = Field(max_length=80, pattern=r"^[0-9]+:slow_ms=[0-9]+(?:\.[0-9]+)?$")
    observed_alert_status: Literal["firing", "resolved", "unknown"]
    window_start: AwareDatetime
    window_end: AwareDatetime
    catalog_version: str
    planner_version: str
    catalog_digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    fingerprint: str = Field(pattern=r"^[a-f0-9]{64}$")
    status: Literal["proposed", "review_only", "insufficient_evidence"]
    target: Target | None
    source_candidates: list[SourceCandidate] = Field(max_length=3)
    reason_codes: list[Reason] = Field(max_length=16)
    safety_limitations: list[Reason] = Field(max_length=16)
    source_limitation_count: int = Field(ge=0)
    risk: Risk
    steps: list[Step] = Field(max_length=12)
    verification: list[Criterion] = Field(max_length=10)
    rollback: Rollback
    requires_approval: bool
    approval_state: Literal["not_requested"] = "not_requested"

    @model_validator(mode="after")
    def validate_graph(self):
        seen = set()
        for number, step in enumerate(self.steps, 1):
            if step.sequence != number or step.step_id in seen or not set(step.depends_on) <= seen:
                raise ValueError("Invalid dependency order")
            seen.add(step.step_id)
        has_proposal = any(s.kind == "conditional_mutation" for s in self.steps)
        if (self.status == "proposed") != has_proposal or self.requires_approval != has_proposal:
            raise ValueError("Plan proposal flags inconsistent")
        if has_proposal and (self.risk != "high" or self.target is None):
            raise ValueError("Proposal lacks target or risk")
        return self


class RemediationPlan(PlanBody):
    id: UUID
    created_at: AwareDatetime

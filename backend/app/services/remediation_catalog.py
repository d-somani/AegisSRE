"""Immutable, versioned descriptions. No command strings or executable handlers."""
from dataclasses import dataclass
from types import MappingProxyType

from app.schemas.remediation import Action, Criterion, Preconditions, Rule, Target

CATALOG_VERSION = "1"
PLANNER_VERSION = "2"
MAX_STEPS = 12
MAX_REFERENCES = 32
MAX_PLAN_BYTES = 65536
MAX_SOURCE_BYTES = 524288
MIN_PROPOSAL_SCORE = 50

TARGETS = MappingProxyType({
    "order-service": "order-service",
    "payment-service": "payment-service",
})


@dataclass(frozen=True)
class ActionTemplate:
    code: str
    description: str
    kind: str = "read_only"
    risk: str = "none"
    requires_approval: bool = False


ACTIONS = MappingProxyType({a.code: a for a in (
    ActionTemplate("inspect_trace", "Inspect the referenced historical request and its linked service operations."),
    ActionTemplate("inspect_error_logs", "Inspect matching application error logs using the saved request identity."),
    ActionTemplate("inspect_workload", "Review current workload identity, desired replicas and readiness."),
    ActionTemplate("review_changes", "Ask an operator to review recent application and configuration changes.", "manual_review"),
    ActionTemplate("compare_latency_traffic", "Compare business latency, traffic and dependency timing with a fresh baseline."),
    ActionTemplate("inspect_pressure", "Review workload and node resource pressure without changing resources."),
    ActionTemplate("inspect_rollout", "Review rollout conditions, events and the intended desired replica count."),
    ActionTemplate("gather_evidence", "Gather missing read-only evidence and ask an operator to review uncertainty."),
    ActionTemplate("review_memory_cause", "Review whether the OOM reflects a memory leak, workload demand or resource sizing.", "manual_review"),
    ActionTemplate("capture_snapshot", "Capture the exact prior resource specification before proposing any future change."),
    ActionTemplate("review_resource_policy", "Review node capacity, resource policy and rollout feasibility.", "manual_review"),
    ActionTemplate("review_memory_proposal", "Conditionally propose a bounded memory adjustment for later human review; amount remains unresolved.",
                   "conditional_mutation", "high", True),
)})
RUNBOOKS = MappingProxyType({
    "downstream_service_failure": ("inspect_trace", "inspect_error_logs", "inspect_workload", "review_changes"),
    "application_error": ("inspect_error_logs", "inspect_workload", "review_changes"),
    "latency_degradation": ("compare_latency_traffic", "inspect_trace", "inspect_pressure"),
    "container_oom": ("inspect_workload", "review_memory_cause", "review_resource_policy", "capture_snapshot", "review_memory_proposal"),
    "workload_unavailable": ("inspect_workload", "inspect_rollout", "review_changes"),
    "unsupported": ("gather_evidence",),
})
PROPOSAL_CHECKS = (
    "incident_active", "workload_identity", "desired_replicas", "current_resources", "node_headroom",
    "resource_policy", "rollout_feasible", "previous_snapshot", "bounded_memory_value", "future_approval",
)
PRECONDITION_DESCRIPTIONS = MappingProxyType({
    "incident_active": "Fresh evidence must confirm that the incident remains firing.",
    "workload_identity": "Revalidate Deployment UID, resourceVersion, selector, pod and container identity for this target.",
    "desired_replicas": "Confirm the intended desired replica count is greater than zero.",
    "current_resources": "Read the current per-container memory requests and limits; never infer prior settings.",
    "node_headroom": "Measure node allocatable memory and aggregate schedulable headroom before sizing a proposal.",
    "resource_policy": "Check the proposed value against an independent resource policy and laptop capacity.",
    "rollout_feasible": "Confirm that the proposed rollout can fit and preserve business availability.",
    "previous_snapshot": "Capture the exact previous resource specification with UID and resourceVersion.",
    "bounded_memory_value": "A later operator must resolve the exact bounded memory value; it remains unknown today.",
    "future_approval": "Later approval must bind exact target, parameters, versions, expiry and fresh preconditions.",
})
ROLLBACK_READ = "Read-only checks do not change workload state."
ROLLBACK_MEMORY = "A future operator may restore the captured prior resource specification only after revalidation and separate authorization."
LIMITATIONS = ("historical_only", "fresh_checks_required")

# Proposed demo observations, not a production service-level objective.
VERIFICATION_POLICY = (
    ("business_requests", "at_least", 20),
    ("error_rate_percent", "at_most", 1),
    ("p95_latency_ms", "less_than", 1000),
    ("ready_replicas", "equals_desired_positive", None),
    ("new_oom_count", "equals", 0),
)


class CatalogError(Exception):
    pass


def validate_catalog():
    if set(PRECONDITION_DESCRIPTIONS) != set(PROPOSAL_CHECKS):
        raise CatalogError("Missing proposal precondition")
    if set(ACTIONS) != set(Action.__args__):
        raise CatalogError("Catalog action mismatch")
    if set(RUNBOOKS) != set(Rule.__args__):
        raise CatalogError("Catalog runbook mismatch")
    if not 1 <= MAX_STEPS <= 12:
        raise CatalogError("Invalid step bound")
    for key, template in ACTIONS.items():
        if key != template.code or not 1 <= len(template.description) <= 300:
            raise CatalogError("Invalid action definition")
        if template.kind not in {"read_only", "manual_review", "conditional_mutation"} or template.risk not in {"none", "low", "medium", "high"}:
            raise CatalogError("Invalid action type")
        mutation = template.kind == "conditional_mutation"
        if mutation != template.requires_approval or mutation and template.risk != "high":
            raise CatalogError("Invalid mutation catalog flags")
        if mutation != (key == "review_memory_proposal"):
            raise CatalogError("Unexpected mutation action")
    for rule, actions in RUNBOOKS.items():
        if not actions or len(actions) > MAX_STEPS or len(actions) != len(set(actions)):
            raise CatalogError("Invalid runbook order")
        if any(code not in ACTIONS for code in actions):
            raise CatalogError("Missing catalog action")
        if rule != "container_oom" and "review_memory_proposal" in actions:
            raise CatalogError("Proposal in unsupported runbook")
    try:
        if set(TARGETS) != {"order-service", "payment-service"}:
            raise CatalogError("Unsupported catalog target")
        for service, workload in TARGETS.items():
            Target(service=service, workload_name=workload)
        if len(VERIFICATION_POLICY) != 5 or len({item[0] for item in VERIFICATION_POLICY}) != 5:
            raise CatalogError("Missing verification criterion")
        for code, comparison, threshold in VERIFICATION_POLICY:
            Criterion(code=code, comparison=comparison, threshold=threshold,
                target=Target(service="payment-service", workload_name="payment-service"),
                required_conditions=["fresh_baseline", "data_present", "business_traffic"])
        for check in PROPOSAL_CHECKS:
            Preconditions(code=check, description=PRECONDITION_DESCRIPTIONS[check])
    except ValueError as exc:
        raise CatalogError("Invalid catalog target") from exc


def snapshot():
    validate_catalog()
    return dict(
        version=CATALOG_VERSION,
        actions={key: vars(value).copy() for key, value in ACTIONS.items()},
        runbooks=dict(RUNBOOKS), targets=dict(TARGETS),
        verification=VERIFICATION_POLICY, proposal_checks=dict(PRECONDITION_DESCRIPTIONS),
        rollback=(ROLLBACK_READ, ROLLBACK_MEMORY), minimum_score=MIN_PROPOSAL_SCORE,
        limits=(MAX_STEPS, MAX_REFERENCES, MAX_PLAN_BYTES, MAX_SOURCE_BYTES),
    )

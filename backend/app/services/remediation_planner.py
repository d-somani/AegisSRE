"""Pure planning from validated historical evidence. No integration clients or I/O."""
from app.schemas.remediation import (
    Criterion, MemoryParameters, PlanBody, Preconditions, Rollback, Step, Target,
)
from app.services import remediation_catalog as catalog
from app.services.remediation_inputs import SourceError, canonical, prepare


def target_for(service):
    return Target(service=service, workload_name=catalog.TARGETS[service])


def verification(targets, oom=False):
    criteria = []
    for target in targets:
        for code, comparison, threshold in catalog.VERIFICATION_POLICY:
            if code == "new_oom_count" and not oom:
                continue
            criteria.append(Criterion(code=code, target=target, comparison=comparison, threshold=threshold,
                required_conditions=["fresh_baseline", "data_present", "business_traffic"]))
    return criteria


def rollback(mutation=False):
    return Rollback(
        applicability="requires_snapshot" if mutation else "not_applicable",
        prerequisites=["previous_snapshot", "workload_identity", "future_approval"] if mutation else [],
        description=catalog.ROLLBACK_MEMORY if mutation else catalog.ROLLBACK_READ,
    )


def plan(incident, report, bundle, prepared=None):
    """Same inputs and versions produce the same body; identity/time are added on commit."""
    data = prepared or prepare(incident, report, bundle)
    reasons = set(data["reasons"])
    candidates = report.candidates
    valid = bool(candidates) and all(item["valid"] for item in data["validated"])
    target = None
    rule = "unsupported"
    refs = []
    status = "insufficient_evidence"
    criteria = []
    proposal = False
    container = None

    if valid:
        lead = candidates[0]
        ranked = sorted(candidates, key=lambda c: (-c.score, c.rule, c.service))
        tied = len(candidates) > 1 and lead.score == ranked[1].score
        ordered = [(c.rule, c.service) for c in candidates] == [(c.rule, c.service) for c in ranked]
        if (report.outcome == "probable" and not tied and ordered and lead.score >= catalog.MIN_PROPOSAL_SCORE
                and report.suspected_service == lead.service):
            target = target_for(lead.service)
            rule = lead.rule
            refs = data["summaries"][0].references
            affected = sorted(data["validated"][0]["affected"])
            criteria = verification([target_for(service) for service in affected], rule == "container_oom")
            status = "review_only"
            container = data["validated"][0]["container"]
            # An OOM proposal is still incomplete and unauthorized. Current
            # preconditions are never satisfied by this historical diagnosis.
            proposal = (rule == "container_oom" and len(candidates) == 1 and data["alert"] == "firing"
                        and "source_conflict" not in reasons and "incident_outside_window" not in reasons
                        and container is not None)
        else:
            status = "review_only" if report.outcome == "ambiguous" else "insufficient_evidence"
            reasons.add("source_uncertain")
    reason_for_rule = {
        "downstream_service_failure": "linked_failure", "application_error": "local_failure",
        "latency_degradation": "measured_latency", "container_oom": "verified_oom",
        "workload_unavailable": "workload_history_unproven", "unsupported": "source_uncertain",
    }
    codes = catalog.RUNBOOKS[rule]
    if not proposal:
        codes = tuple(code for code in codes if code != "review_memory_proposal")
    steps = []
    for number, code in enumerate(codes, 1):
        template = catalog.ACTIONS[code]
        mutation = template.kind == "conditional_mutation"
        steps.append(Step(
            step_id=f"s{number}", sequence=number, action_code=code, kind=template.kind,
            target=target, rationale_code=reason_for_rule[rule], description=template.description,
            references=refs, preconditions=[
                Preconditions(code=check, description=catalog.PRECONDITION_DESCRIPTIONS[check],
                              expected="captured" if check == "previous_snapshot" else
                              "resolved_with_bounds" if check == "bounded_memory_value" else "confirmed")
                for check in catalog.PROPOSAL_CHECKS
            ] if mutation else [],
            depends_on=[f"s{number-1}"] if number > 1 else [], risk=template.risk,
            requires_approval=template.requires_approval, executable=False,
            parameters=MemoryParameters(container_name=container) if mutation else None,
            rollback=rollback(mutation), verification=criteria if mutation else [],
        ))
    if proposal:
        status = "proposed"
    reasons.add(reason_for_rule[rule])
    result = PlanBody(
        incident_id=incident.id, diagnosis_id=report.id, evidence_bundle_id=bundle.id,
        source_outcome=report.outcome, source_rules_version=report.rules_version,
        observed_alert_status=data["alert"], window_start=bundle.window_start, window_end=bundle.window_end,
        catalog_version=catalog.CATALOG_VERSION, planner_version=catalog.PLANNER_VERSION,
        catalog_digest=data["catalog_digest"], fingerprint=data["fingerprint"], status=status, target=target,
        source_candidates=data["summaries"], reason_codes=sorted(reasons),
        safety_limitations=sorted(set(catalog.LIMITATIONS) | ({"source_conflict"} if "source_conflict" in reasons else set())),
        source_limitation_count=len(report.limitations), risk="high" if proposal else "none",
        steps=steps, verification=criteria, rollback=rollback(proposal), requires_approval=proposal,
    )
    canonical(result.model_dump(), catalog.MAX_PLAN_BYTES)
    return result

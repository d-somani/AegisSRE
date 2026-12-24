"""Synthetic saved evidence follows the actual Day 13 normalizer contract."""
from copy import deepcopy
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from test_diagnosis import NOW, bundle, failure, log, span, item
from test_diagnosis_hardening import oom_pod
from app.schemas.diagnosis import DiagnosisReport
from app.schemas.remediation import Step, Target
from app.services.diagnosis_engine import analyze
from app.services.remediation_planner import plan
from app.services.remediation_inputs import SourceError, digest, prepare
from app.services import remediation_catalog as catalog


def sources(kind="downstream_service_failure", alert="firing"):
    trace = failure()
    for entry in trace.data[0]["spans"]:
        entry["service"] = {"caller": "order-service", "dependency": "payment-service"}[entry["service"]]
    logs = log()
    logs.data[0]["parsed"]["service"] = "payment-service"
    service = "order-service"
    items = [trace, logs]
    if kind == "application_error":
        trace.data[0]["spans"] = [trace.data[0]["spans"][-1]]
        items = [trace, logs]
        service = "payment-service"
    if kind == "latency_degradation":
        trace.data[0]["spans"] = [span("a", None, "payment-service", "server", 200, 1500)]
        items = [trace]
        service = "payment-service"
    if kind == "container_oom":
        pod = oom_pod()
        pod.update(name="payment-service-demo", labels={"app": "payment-service"})
        items = [item("kubernetes", "current_pods", [pod])]
        service = "payment-service"
    if kind == "insufficient":
        items = []
        service = "payment-service"
    evidence = bundle(items)
    evidence.service = service
    incident = SimpleNamespace(id=evidence.incident_id, namespace="aegis-apps", service=service,
                               starts_at=NOW, alert_status=alert)
    result = analyze(evidence, NOW)
    report = DiagnosisReport(id=uuid4(), incident_id=incident.id, evidence_bundle_id=evidence.id,
        rules_version="2:slow_ms=1000", created_at=NOW, window_start=evidence.window_start,
        window_end=evidence.window_end, collection_time=evidence.collection_completed_at, **result)
    return incident, report, evidence


def assert_no_proposal(result):
    assert result.status != "proposed" and not result.requires_approval
    assert all(not step.executable and step.kind != "conditional_mutation" for step in result.steps)


def test_downstream_target_is_payment_not_caller():
    result = plan(*sources())
    assert result.status == "review_only"
    assert result.target == Target(service="payment-service", workload_name="payment-service")
    assert result.steps[0].action_code == "inspect_trace"
    assert result.steps[0].references
    assert {v.target.service for v in result.verification} == {"order-service", "payment-service"}
    assert all(v.state == "unverified" for v in result.verification)
    assert_no_proposal(result)


@pytest.mark.parametrize("kind", ["application_error", "latency_degradation", "insufficient"])
def test_read_only_rules(kind):
    result = plan(*sources(kind))
    assert_no_proposal(result)
    assert result.status == ("insufficient_evidence" if kind == "insufficient" else "review_only")


def test_oom_conditional_safety_contract():
    result = plan(*sources("container_oom"))
    assert result.status == "proposed" and result.requires_approval and result.risk == "high"
    change = result.steps[-1]
    assert change.kind == "conditional_mutation" and change.executable is False
    assert change.parameters.desired_memory_mib is None and change.parameters.required_to_resolve
    assert change.parameters.container_name == "app"
    assert {p.code for p in change.preconditions} == set(catalog.PROPOSAL_CHECKS)
    assert all(p.state == "unverified" for p in change.preconditions)
    assert change.rollback.applicability == "requires_snapshot"
    assert {v.code for v in change.verification} == {v[0] for v in catalog.VERIFICATION_POLICY}
    assert result.approval_state == "not_requested"


@pytest.mark.parametrize("alert", ["resolved", "unknown", None])
def test_resolved_or_unknown_alert_never_proposes(alert):
    result = plan(*sources("container_oom", alert))
    assert_no_proposal(result)
    assert result.status == "review_only"


@pytest.mark.parametrize("change", ["ambiguous", "conflict", "tie", "unrelated_ref", "wrong_namespace",
    "wrong_service", "missing_time", "missing_uid", "missing_labels", "missing_container", "exit137", "old_oom"])
def test_oom_abstention(change):
    incident, report, evidence = sources("container_oom")
    pod = evidence.items[0].data[0]
    if change == "ambiguous": report.outcome = "ambiguous"
    if change == "conflict": report.candidates[0].contradictions = ["PRIVATE_INJECTION"]
    if change == "tie": report.candidates.append(report.candidates[0].model_copy(deep=True))
    if change == "unrelated_ref": report.candidates[0].references[0].record = "logs/0"
    if change == "wrong_namespace": evidence.namespace = "kube-system"
    if change == "wrong_service": report.candidates[0].service = "arbitrary-workload"
    if change == "missing_time": pod["containers"][0]["last_state"].pop("finished_at")
    if change == "missing_uid": pod.pop("uid")
    if change == "missing_labels": pod.pop("labels")
    if change == "missing_container": pod["containers"][0].pop("name")
    if change == "exit137": pod["containers"][0]["last_state"].update(reason="Error", exit_code=137)
    if change == "old_oom": pod["containers"][0]["last_state"]["finished_at"] = (NOW-timedelta(days=1)).isoformat()
    result = plan(incident, report, evidence)
    assert_no_proposal(result)
    assert "PRIVATE_INJECTION" not in result.model_dump_json()


@pytest.mark.parametrize("change", ["502only", "reverse", "other_trace", "missing_parent"])
def test_forged_downstream_report_requires_actual_chain(change):
    incident, report, evidence = sources()
    spans = evidence.items[0].data[0]["spans"]
    if change == "502only": evidence.items[0].data[0]["spans"] = spans[:1]
    if change == "reverse": spans[2]["parent_span_id"] = "a"
    if change == "other_trace":
        evidence.items[0].data = [dict(trace_id="one", spans=spans[:2]), dict(trace_id="two", spans=spans[2:])]
    if change == "missing_parent": spans[1]["parent_span_id"] = "absent"
    result = plan(incident, report, evidence)
    assert result.target is None
    assert_no_proposal(result)


@pytest.mark.parametrize("status", [400, 405, 422])
def test_client_error_cannot_validate_a_forged_server_failure(status):
    incident, report, evidence = sources("application_error")
    evidence.items[0].data[0]["spans"][0].update(http_status=status, is_error=True)
    evidence.items[1].data[0]["parsed"]["status_code"] = status
    result = plan(incident, report, evidence)
    assert result.target is None
    assert_no_proposal(result)


@pytest.mark.parametrize("value", ["NaN", "Inf", "-1", None])
def test_invalid_metric_cannot_validate_latency(value):
    incident, report, evidence = sources("latency_degradation")
    evidence.items = [item("prometheus", "p95_latency", [dict(value=[NOW.timestamp(), value])]),
                      item("prometheus", "throughput", [dict(value=[NOW.timestamp(), "0"])])]
    result = plan(incident, report, evidence)
    assert result.target is None
    assert_no_proposal(result)


def test_injection_is_not_copied_and_duplicate_evidence_is_stable():
    incident, report, evidence = sources()
    original = plan(incident, report, evidence)
    report.candidates[0].explanation = "PASSWORD_SENTINEL; arbitrary shell https://external.invalid"
    report.limitations.append("PASSWORD_SENTINEL")
    evidence.items[1].data[0]["parsed"]["message"] = "PASSWORD_SENTINEL"
    result = plan(incident, report, evidence)
    assert "PASSWORD_SENTINEL" not in result.model_dump_json()
    report.candidates[0].references *= 2
    result = plan(incident, report, evidence)
    assert len(result.steps[0].references) == len(original.steps[0].references)
    first = plan(incident, report, evidence)
    evidence.items.reverse()
    second = plan(incident, report, evidence)
    assert first == second


def test_catalog_and_graph_invariants(monkeypatch):
    catalog.validate_catalog()
    incident, report, evidence = sources("container_oom")
    result = plan(incident, report, evidence)
    with pytest.raises(ValidationError):
        Step(**{**result.steps[-1].model_dump(), "executable": True})
    with pytest.raises(ValidationError):
        Step(**{**result.steps[-1].model_dump(), "requires_approval": False})
    with pytest.raises(ValidationError):
        Step(**{**result.steps[-1].model_dump(), "risk": "low"})
    monkeypatch.setattr(catalog, "RUNBOOKS", {"container_oom": ("missing",)})
    with pytest.raises(catalog.CatalogError):
        catalog.validate_catalog()


def test_bounds_and_version_identity(monkeypatch):
    incident, report, evidence = sources()
    original = plan(incident, report, evidence)
    report.created_at += timedelta(days=1)
    assert plan(incident, report, evidence).fingerprint == original.fingerprint
    monkeypatch.setattr(catalog, "PLANNER_VERSION", "999")
    assert plan(incident, report, evidence).fingerprint != original.fingerprint
    monkeypatch.setattr(catalog, "MAX_PLAN_BYTES", 10)
    with pytest.raises(SourceError):
        plan(incident, report, evidence)


def test_deep_malformed_source_fails_closed():
    incident, report, evidence = sources()
    nested = []
    root = nested
    for _ in range(25):
        child = [nested]
        nested = child
    evidence.items[0].data = nested
    with pytest.raises(SourceError):
        plan(incident, report, evidence)


def test_no_external_calls(monkeypatch):
    import httpx
    import subprocess
    from app.integrations.rabbitmq import RabbitMQClient
    from app.integrations.kubernetes_client import KubernetesClient
    from app.integrations.ollama import Ollama
    def forbidden(*args, **kwargs):
        raise AssertionError("External call from pure planner")
    monkeypatch.setattr(httpx.Client, "request", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(RabbitMQClient, "channel", forbidden)
    monkeypatch.setattr(KubernetesClient, "from_environment", forbidden)
    monkeypatch.setattr(Ollama, "generate", forbidden)
    assert plan(*sources()).status == "review_only"


@pytest.mark.parametrize("change", ["wrong_type", "out_of_window", "other_namespace"])
def test_reference_existence_alone_is_insufficient(change):
    incident, report, evidence = sources()
    if change == "wrong_type":
        metric = item("prometheus", "availability", [dict(value=[NOW.timestamp(), "1"])])
        evidence.items.append(metric)
        reference = report.candidates[0].references[0].model_copy(update={
            "item_id": metric.id, "record": "series/0/samples/0"})
        report.candidates[0].references.append(reference)
    if change == "out_of_window":
        evidence.items[0].data[0]["spans"][-1]["start_time_us"] = int((NOW+timedelta(days=1)).timestamp()*1e6)
    if change == "other_namespace":
        evidence.items[1].data[0]["labels"] = {"namespace": "kube-system"}
    result = plan(incident, report, evidence)
    assert result.target is None and result.status == "insufficient_evidence"


@pytest.mark.parametrize("desired", [0, None, 1])
def test_workload_snapshot_cannot_establish_historical_unavailability(desired):
    incident, report, evidence = sources("application_error")
    evidence.items = [item("kubernetes", "current_deployment", {
        "name":"payment-service","namespace":"aegis-apps","desired_replicas":desired,"ready_replicas":0})]
    report.candidates[0].rule = "workload_unavailable"
    result = plan(incident, report, evidence)
    assert result.target is None
    assert_no_proposal(result)


def test_unknown_rule_and_bad_score_are_safe_abstentions():
    incident, report, evidence = sources("container_oom")
    report.candidates[0].rule = "untrusted_rule"
    result = plan(incident, report, evidence)
    assert result.source_candidates[0].rule == "unsupported"
    assert_no_proposal(result)
    report.candidates[0].rule = "container_oom"
    report.candidates[0].score = 100
    assert_no_proposal(plan(incident, report, evidence))


def test_reference_bound_and_oversized_source():
    incident, report, evidence = sources()
    reference = report.candidates[0].references[0]
    report.candidates[0].references = [reference.model_copy(update={"record": f"logs/{i}"}) for i in range(33)]
    with pytest.raises(SourceError):
        plan(incident, report, evidence)
    incident, report, evidence = sources()
    evidence.items[1].data[0]["message"] = "x" * 65537
    with pytest.raises(SourceError):
        plan(incident, report, evidence)


def test_catalog_revision_and_policy_change_identity(monkeypatch):
    incident, report, evidence = sources()
    first = plan(incident, report, evidence)
    monkeypatch.setattr(catalog, "CATALOG_VERSION", "2")
    second = plan(incident, report, evidence)
    assert second.catalog_digest != first.catalog_digest and second.fingerprint != first.fingerprint


def test_proposed_dependency_order_and_memory_value_are_enforced():
    from app.schemas.remediation import PlanBody, MemoryParameters
    result = plan(*sources("container_oom"))
    with pytest.raises(ValidationError):
        MemoryParameters(desired_memory_mib=1024, container_name="app")
    bad = result.steps[0].model_copy(update={"depends_on": ["s12"]})
    with pytest.raises(ValidationError):
        PlanBody(**{**result.model_dump(), "steps": [bad] + result.steps[1:]})


def test_latency_validation_respects_saved_rules_threshold():
    incident, report, evidence = sources("latency_degradation")
    report.rules_version = "2:slow_ms=2000"
    # The measured 1500 ms span cannot validate a claim using a 2000 ms rule.
    result = plan(incident, report, evidence)
    assert result.target is None
    assert_no_proposal(result)


def test_incident_can_name_downstream_endpoint_with_linked_caller_latency():
    incident, report, evidence = sources()
    incident.service = evidence.service = "payment-service"
    evidence.items[0].data.append(dict(trace_id="successful-request",
        spans=[span("slow", None, "order-service", "server", 200, 1500)]))
    report = DiagnosisReport(**{**report.model_dump(), **analyze(evidence, NOW)})
    result = plan(incident, report, evidence)
    assert result.status == "review_only" and result.target.service == "payment-service"
    assert len(result.source_candidates) == 2
    assert_no_proposal(result)


def test_real_internal_ancestry_bridge_is_validated_and_cited():
    incident, report, evidence = sources()
    spans = evidence.items[0].data[0]["spans"]
    spans[1]["parent_span_id"] = "bridge"
    spans.append(span("bridge", "a", "order-service", "internal", 500))
    report = DiagnosisReport(**{**report.model_dump(), **analyze(evidence, NOW)})
    result = plan(incident, report, evidence)
    assert result.status == "review_only" and result.target.service == "payment-service"
    assert any(ref.role == "ancestry_bridge" for ref in result.steps[0].references)

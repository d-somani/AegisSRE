from copy import deepcopy
from datetime import timedelta
from unittest.mock import patch

import pytest

from test_diagnosis import NOW, bundle, failure, item, log, span
from test_async_jobs import db
from app.services.diagnosis_engine import analyze
from app.services import evidence_normalizer as normalizer


def candidates(evidence, rule):
    return [c for c in analyze(bundle(evidence), NOW)["candidates"] if c["rule"] == rule]


def identified_log(status=500, span_id="c"):
    result = log(status)
    result.data[0]["parsed"]["span_id"] = span_id
    return result


def test_actual_ancestor_among_multiple_failed_servers():
    evidence = failure()
    # "0" sorts before "a", but it is unrelated to client b.
    evidence.data[0]["spans"].insert(0, span("0", None, "caller", "server", 502))
    result = candidates([evidence], "downstream_service_failure")
    assert len(result) == 1 and result[0]["service"] == "dependency"


@pytest.mark.parametrize("parent", ["missing", "b", "cycle"])
def test_missing_and_cyclic_ancestry_abstains(parent):
    evidence = failure()
    evidence.data[0]["spans"][1]["parent_span_id"] = parent
    if parent == "cycle":
        evidence.data[0]["spans"].append(span("cycle", "b", "caller", "internal", 500))
    assert candidates([evidence], "downstream_service_failure") == []


@pytest.mark.parametrize("status", [200, 500])
def test_other_operation_neither_contradicts_nor_corroborates(status):
    evidence = failure()
    evidence.data[0]["spans"].append(span("other", None, "dependency", "server", status))
    result = candidates([evidence, identified_log(status, "other")], "downstream_service_failure")
    assert result[0]["score"] == 50


def test_matching_child_operation_corroborates():
    evidence = failure()
    evidence.data[0]["spans"].append(span("internal", "c", "dependency", "internal", 500))
    assert candidates([evidence, identified_log(500, "internal")], "downstream_service_failure")[0]["score"] == 70


def test_unknown_operation_identity_cannot_increase_score():
    unidentified = log()
    unidentified.data[0]["parsed"].pop("span_id")
    assert candidates([failure(), unidentified], "downstream_service_failure")[0]["score"] == 50


@pytest.mark.parametrize("status", [400, 405, 422])
def test_4xx_error_flag_does_not_mean_server_failure(status):
    evidence = failure()
    evidence.data[0]["spans"] = [span("a", None, "svc", "server", status)]
    evidence.data[0]["spans"][0]["is_error"] = True
    assert analyze(bundle([evidence]), NOW)["outcome"] == "insufficient_evidence"


def test_budget_counts_nested_and_malformed_records(monkeypatch):
    monkeypatch.setattr(normalizer, "MAX_RECORDS", 8)
    evidence = failure()
    evidence.data = [{"trace_id": str(i), "spans": [None] * 20} for i in range(20)]
    original = normalizer.name
    calls = []
    def counted(value):
        calls.append(value)
        return original(value)
    monkeypatch.setattr(normalizer, "name", counted)
    _, gaps = normalizer.normalize(bundle([evidence]))
    assert len(calls) <= 8
    assert any("limit" in gap.lower() or "truncat" in gap.lower() for gap in gaps)


def oom_pod():
    return dict(name="dependency-abc", uid="pod-1", namespace="aegis-apps",
        labels={"app":"dependency"}, container_names=["app"],
        created_at=(NOW-timedelta(hours=1)).isoformat(),
        containers=[dict(name="app",last_state=dict(type="terminated",reason="OOMKilled",
        started_at=(NOW-timedelta(minutes=1)).isoformat(),finished_at=NOW.isoformat()))])


@pytest.mark.parametrize("change", ["no_labels", "other_label", "no_uid", "no_container", "other_container", "future_creation", "before_incident"])
def test_oom_requires_workload_container_and_incident_identity(change):
    pod = oom_pod()
    if change == "no_labels": pod.pop("labels")
    if change == "other_label": pod["labels"]["app"] = "unrelated"
    if change == "no_uid": pod.pop("uid")
    if change == "no_container": pod["containers"][0].pop("name")
    if change == "other_container": pod["containers"][0]["name"] = "sidecar"
    if change == "future_creation": pod["created_at"] = (NOW+timedelta(seconds=1)).isoformat()
    if change == "before_incident":
        pod["containers"][0]["last_state"]["finished_at"] = (NOW-timedelta(seconds=1)).isoformat()
    assert candidates([item("kubernetes","current_pods",[pod])], "container_oom") == []


def test_verified_oom_retains_container_reference():
    result = candidates([item("kubernetes","current_pods",[oom_pod()])], "container_oom")
    assert len(result) == 1


def test_old_rules_report_is_retrieved_without_analysis(db):
    from test_diagnosis_storage import saved
    from app.services.diagnosis_service import DiagnosisService
    factory, incident, evidence = saved(db)
    service = DiagnosisService(factory)
    report, _ = service.create(incident, evidence.id, rules="old-version")
    with patch("app.services.diagnosis_service.analyze", side_effect=AssertionError("Analysis repeated")), patch(
        "app.services.diagnosis_service.PostgresEvidenceRepository._to_schema",
        side_effect=AssertionError("Evidence deserialized on repeat"),
    ):
        repeated, created = service.create(incident, evidence.id, rules="old-version")
        assert repeated.id == report.id and created is False
        with pytest.raises(LookupError):
            service.create(__import__("uuid").uuid4(), evidence.id, rules="old-version")


def test_nearest_healthy_server_does_not_borrow_outer_failure():
    evidence = failure()
    evidence.data[0]["spans"][0]["http_status"] = 200
    evidence.data[0]["spans"][0]["is_error"] = False
    evidence.data[0]["spans"][0]["parent_span_id"] = "outer"
    evidence.data[0]["spans"].append(span("outer",None,"caller","server",502))
    assert candidates([evidence], "downstream_service_failure") == []


def test_same_operation_conflict_is_still_reported():
    result = candidates([failure(), identified_log(200)], "downstream_service_failure")
    assert result[0]["score"] == 25 and result[0]["contradiction_points"] == 25


@pytest.mark.parametrize("source", ["loki", "prometheus", "kubernetes"])
def test_every_nested_source_shares_one_visit_budget(monkeypatch, source):
    monkeypatch.setattr(normalizer, "MAX_RECORDS", 9)
    visited = []
    original = normalizer.RecordBudget.records
    def counted(self, values):
        for entry in original(self, values):
            visited.append(entry[0])
            yield entry
    monkeypatch.setattr(normalizer.RecordBudget, "records", counted)
    if source == "loki":
        evidence = item(source, "trace_correlated_logs", [{"logs":[None]*30}]*30)
    elif source == "prometheus":
        evidence = item(source, "error_rate_history", [{"values":[None]*30}]*30)
    else:
        pod = oom_pod()
        pod["containers"] *= 30
        evidence = item(source, "current_pods", [pod]*30)
    _, gaps = normalizer.normalize(bundle([evidence]))
    assert len(visited) == 9
    assert "Record limit reached; evidence truncated" in gaps


def test_correlated_reference_preserves_group_and_log_position():
    evidence = item("loki", "trace_correlated_logs", [
        {"logs":[None]}, {"logs":identified_log().data}])
    facts, _ = normalizer.normalize(bundle([evidence]))
    assert facts[0]["reference"]["record"] == "groups/1/logs/0"


@pytest.mark.parametrize("change", ["missing_time", "exit_137_only", "other_namespace", "old_uid_timing"])
def test_oom_does_not_use_incomplete_or_reused_pod_identity(change):
    pod = oom_pod()
    if change == "missing_time": pod["containers"][0]["last_state"].pop("finished_at")
    if change == "exit_137_only":
        pod["containers"][0]["last_state"].update(reason="Error",exit_code=137)
    if change == "other_namespace": pod["namespace"]="kube-system"
    if change == "old_uid_timing":
        pod["uid"]="replacement-pod"
        pod["created_at"]=(NOW+timedelta(seconds=2)).isoformat()
    assert candidates([item("kubernetes","current_pods",[pod])], "container_oom") == []


def test_rule_change_preserves_old_report_and_creates_new_version(db):
    from test_diagnosis_storage import saved
    from app.services.diagnosis_service import DiagnosisService
    from app.services.diagnosis_engine import RULES_VERSION
    factory, incident, evidence = saved(db)
    service = DiagnosisService(factory)
    old, _ = service.create(incident,evidence.id,rules="1")
    new, created = service.create(incident,evidence.id)
    assert RULES_VERSION == "2" and created and old.id != new.id
    assert service.get(incident,old.id) == old

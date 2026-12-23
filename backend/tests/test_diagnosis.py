from copy import deepcopy
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.schemas.evidence import EvidenceBundle, EvidenceItem
from app.services.diagnosis_engine import analyze
from app.services.evidence_normalizer import normalize

NOW = datetime(2026,12,22,9,4,tzinfo=timezone.utc)


def item(source, name, data, status="success"):
    return EvidenceItem(source=source,name=name,data=data,status=status,collected_at=NOW)


def span(sid, parent, service, kind, status, duration=100):
    return dict(span_id=sid,parent_span_id=parent,service=service,kind=kind,
                operation="POST /business",http_status=status,is_error=status>=500,
                start_time_us=int(NOW.timestamp()*1e6),duration_ms=duration)


def failure():
    return item("jaeger","distributed_traces",[dict(trace_id="trace1",spans=[
        span("a",None,"caller","server",502),
        span("b","a","caller","client",500),
        span("c","b","dependency","server",500)])])


def log(status=500, trace="trace1"):
    return item("loki","server_errors",[dict(timestamp_ns=str(int(NOW.timestamp()*1e9)),
        parsed=dict(service="dependency",trace_id=trace,span_id="c",status_code=status,message="PASSWORD_SENTINEL"))])


def bundle(items):
    return EvidenceBundle(incident_id=uuid4(),service="dependency",namespace="aegis-apps",
        window_start=NOW-timedelta(minutes=5),window_end=NOW+timedelta(minutes=5),
        collection_started_at=NOW,collection_completed_at=NOW,status="complete",items=items)


def test_chain_scoring_and_privacy():
    b=bundle([failure(),log()])
    r=analyze(b,NOW)
    f=r["candidates"][0]
    assert r["suspected_service"]=="dependency"
    assert f["rule"]=="downstream_service_failure"
    assert (f["base_points"],f["corroboration_points"],f["score"])==(50,20,70)
    assert f["affected_services"]==["caller","dependency"]
    assert "PASSWORD_SENTINEL" not in str(r)


@pytest.mark.parametrize("change",["unrelated","reverse","502only","4xx","missingparent"])
def test_false_chain(change):
    f=failure()
    spans=f.data[0]["spans"]
    if change=="unrelated":
        f.data=[dict(trace_id="t1",spans=spans[:2]),dict(trace_id="t2",spans=spans[2:])]
    if change=="reverse": spans[2]["parent_span_id"]="a"
    if change=="502only": f.data[0]["spans"]=spans[:1]
    if change=="4xx":
        for s in spans: s.update(http_status=422,is_error=False)
    if change=="missingparent": spans[1]["parent_span_id"]="absent"
    assert all(c["rule"]!="downstream_service_failure" for c in analyze(bundle([f]),NOW)["candidates"])


@pytest.mark.parametrize("items",[[],[item("jaeger","distributed_traces",[], "failed")],
    [item("prometheus","availability",[dict(value=[NOW.timestamp(),"1"])])]])
def test_insufficient(items):
    assert analyze(bundle(items),NOW)["outcome"]=="insufficient_evidence"


def test_shuffling_and_duplicates():
    b=bundle([failure(),log()])
    expected=analyze(b,NOW)
    b.items.reverse()
    assert analyze(b,NOW)==expected
    b.items[1].data[0]["spans"]*=2
    b.items[0].data*=2
    assert analyze(b,NOW)==expected


def test_missing_jaeger_and_invalid_siblings():
    good=log()
    good.data.insert(0,None)
    r=analyze(bundle([good,item("jaeger","distributed_traces",[], "failed")]),NOW)
    assert r["candidates"][0]["rule"]=="application_error"
    assert "jaeger collection failed" in r["limitations"]


@pytest.mark.parametrize("duration,expected",[(999,False),(1000,True),(1001,True)])
def test_latency_boundary(duration,expected):
    f=failure()
    f.data[0]["spans"]=[span("a",None,"svc","server",200,duration)]
    assert bool(analyze(bundle([f]),NOW)["candidates"])==expected


def test_invalid_metric_no_traffic():
    items=[item("prometheus","p95_latency",[dict(value=[NOW.timestamp(),"2"])]),
           item("prometheus","throughput",[dict(value=[NOW.timestamp(),"0"])]),
           item("prometheus","error_rate",[dict(value=[NOW.timestamp(),"NaN"])])]
    assert analyze(bundle(items),NOW)["outcome"]=="insufficient_evidence"


def test_contradiction_and_tie():
    r=analyze(bundle([failure(),log(200)]),NOW)
    assert r["candidates"][0]["score"]==25
    assert r["outcome"]=="insufficient_evidence"
    a=failure()
    a.data[0]["spans"]=[span("a",None,"x","server",500),span("b",None,"y","server",500)]
    assert analyze(bundle([a]),NOW)["outcome"]=="ambiguous"


def test_oom_window_and_uid():
    pod=dict(uid="pod-1",name="dependency-abc",namespace="aegis-apps",
        labels={"app":"dependency"},container_names=["app"],
        created_at=(NOW-timedelta(hours=1)).isoformat(),containers=[dict(name="app",last_state={
        "type":"terminated","reason":"OOMKilled","started_at":(NOW-timedelta(minutes=1)).isoformat(),
        "finished_at":NOW.isoformat(),"exit_code":137})])
    f=item("kubernetes","current_pods",[pod])
    assert analyze(bundle([f]),NOW)["candidates"][0]["rule"]=="container_oom"
    pod["containers"][0]["last_state"]["finished_at"]=(NOW-timedelta(days=1)).isoformat()
    assert analyze(bundle([f]),NOW)["outcome"]=="insufficient_evidence"
    pod["namespace"]="other"
    assert not normalize(bundle([f]))[0]

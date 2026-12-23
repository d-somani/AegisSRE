"""Set POSTGRES_DB to a separate day12_test_* database for the concurrency tests."""
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy import create_engine, event, func, select, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, get_database_url
from app.main import app
from app.models.evidence import EvidenceBundleModel
from app.repositories import investigation_jobs as jobs
from app.schemas.evidence import EvidenceBundle, EvidenceItem
from app.schemas.investigation import InvestigationRequest
from app.services.job_runner import message_job_id


@pytest.fixture
def db(monkeypatch):
    if not os.getenv("POSTGRES_DB", "").startswith("day12_test_"):
        pytest.skip("Requires isolated day12_test_* PostgreSQL database")
    # A fresh schema per case also isolates concurrent connections.
    schema = "case_" + uuid4().hex
    engine = create_engine(get_database_url(), connect_args={"options": f"-csearch_path={schema}"})
    with engine.begin() as conn:
        assert conn.scalar(text("SELECT current_database()")) == os.environ["POSTGRES_DB"]
        assert conn.scalar(text("SELECT current_database()")).startswith("day12_test_")
        conn.execute(text(f"CREATE SCHEMA {schema}"))
        Base.metadata.create_all(conn)
    factory = sessionmaker(engine, expire_on_commit=False)
    monkeypatch.setattr(jobs, "get_session_factory", lambda: factory)
    incident = uuid4()
    instant = datetime.now(timezone.utc)
    with factory.begin() as s:
        s.add(jobs.IncidentModel(id=incident, fingerprint=str(incident), alert_name="test", title="test",
              service="payment-service", namespace="aegis-apps", category="application", severity="info",
              alert_status="firing", status="detected", starts_at=instant, created_at=instant,
              updated_at=instant, occurrence_count=1, labels={}, annotations={}))
    yield factory, incident
    engine.dispose()


@pytest.mark.parametrize("window", [0, 1, 60, 61])
def test_window(window):
    if 1 <= window <= 60:
        assert InvestigationRequest(window_minutes=window).window_minutes == window
    else:
        with pytest.raises(ValidationError):
            InvestigationRequest(window_minutes=window)


def test_input():
    with pytest.raises(ValidationError):
        InvestigationRequest(evaluation_time=datetime.now())
    for body in (b"null", b"{}", b"bad", b'{"job_id":42}'):
        with pytest.raises(ValueError):
            message_job_id(body)


def test_api(db):
    factory, incident = db
    client = TestClient(app)
    path = f"/api/v1/incidents/{incident}/investigation-jobs"
    assert client.post(path, json={"window_minutes":61}).status_code == 422
    assert client.post(path.replace(str(incident),"invalid"), json={}).status_code == 422
    assert client.post(path.replace(str(incident),str(uuid4())), json={}).status_code == 404
    assert client.get(f"/api/v1/investigation-jobs/{uuid4()}").status_code == 404
    with factory.begin() as s:
        s.get(jobs.IncidentModel, incident).namespace = "kube-system"
    assert client.post(path, json={}).status_code == 422
    with factory.begin() as s:
        assert s.scalar(select(func.count()).select_from(jobs.Event)) == 0
        assert s.scalar(select(func.count()).select_from(jobs.Job)) == 0
        s.get(jobs.IncidentModel, incident).namespace = "aegis-apps"
    response = client.post(path, json={})
    assert response.status_code == 202
    assert client.get(response.headers["Location"]).json() == response.json()
    assert "claim_token" not in response.json()
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(jobs.Event)) == 1
        assert s.get(jobs.IncidentModel,incident).status == "detected"


def test_database_unavailable(monkeypatch):
    def unavailable(*args):
        raise OperationalError(None, None, Exception("private detail"))
    monkeypatch.setattr(jobs,"create_job",unavailable)
    r = TestClient(app).post(f"/api/v1/incidents/{uuid4()}/investigation-jobs",json={})
    assert r.status_code == 503 and "private detail" not in r.text


def test_create_rollback(db, monkeypatch):
    factory, incident = db
    def invalid_event(session, job, due):
        session.add(jobs.Event(id=uuid4(), job_id=job.id))
    monkeypatch.setattr(jobs, "enqueue", invalid_event)
    from sqlalchemy.exc import IntegrityError
    with pytest.raises(IntegrityError):
        jobs.create_job(incident, InvestigationRequest())
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(jobs.Job)) == 0
        assert s.scalar(select(func.count()).select_from(jobs.Event)) == 0


def test_publisher_claims(db):
    factory, incident = db
    jobs.create_job(incident, InvestigationRequest())
    with ThreadPoolExecutor(2) as pool:
        claims = list(pool.map(lambda _: jobs.claim_event(), range(2)))
    claim, = [c for c in claims if c]
    with factory.begin() as s:
        s.get(jobs.Event,claim.id).publish_lease_expires_at = jobs.now(s) - timedelta(seconds=1)
    new = jobs.claim_event()
    assert new.id == claim.id and new.publish_claim_token != claim.publish_claim_token
    jobs.finish_event(claim,True)
    jobs.finish_event(new,False)
    with factory() as s:
        row=s.get(jobs.Event,claim.id)
        assert not row.published_at and row.available_at > jobs.now(s) and row.publish_attempts == 2


def test_recovery_and_retries(db):
    factory, incident = db
    job = jobs.create_job(incident, InvestigationRequest())
    with ThreadPoolExecutor(2) as pool:
        claims = list(pool.map(lambda worker: jobs.claim_job(job.id,worker), ["a","b"]))
    first, = [c for c in claims if c]
    with factory.begin() as s:
        s.get(jobs.Job,job.id).lease_expires_at = jobs.now(s) - timedelta(seconds=1)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(lambda _: jobs.recover(),range(2)))
    assert jobs.claim_job(job.id,"early") is None
    for attempt in (2,3):
        with factory.begin() as s:
            s.get(jobs.Job,job.id).next_attempt_at = jobs.now(s)
        claim = jobs.claim_job(job.id,"next")
        assert claim.attempt_count == attempt and claim.evaluation_time == first.evaluation_time
        jobs.finish_job(first)
        assert jobs.get_job(job.id).status == "running"
        jobs.finish_job(claim)
    assert jobs.get_job(job.id).status == "failed"
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(jobs.Event)) == 3


def test_atomic_result_and_replay(db):
    factory, incident = db
    job = jobs.create_job(incident, InvestigationRequest())
    claim = jobs.claim_job(job.id, "test")
    instant = job.evaluation_time
    bundle = EvidenceBundle(incident_id=incident, service="payment-service", namespace="aegis-apps",
        window_start=instant-timedelta(minutes=15), window_end=instant, collection_started_at=instant,
        collection_completed_at=instant,status="partial",items=[
            EvidenceItem(source="loki",name="logs",status="success",collected_at=instant,data=[]),
            EvidenceItem(source="jaeger",name="traces",status="failed",collected_at=instant,error="Unavailable")])
    def fail(*args):
        raise RuntimeError("injected final update failure")
    event.listen(jobs.Job, "before_update", fail)
    try:
        with pytest.raises(RuntimeError):
            jobs.finish_job(claim,bundle)
    finally:
        event.remove(jobs.Job, "before_update", fail)
    with factory() as s:
        assert s.get(EvidenceBundleModel,bundle.id) is None
    jobs.finish_job(claim,bundle)
    assert jobs.claim_job(job.id,"redelivery") is None
    jobs.finish_job(claim,bundle)
    assert jobs.get_job(job.id).evidence_bundle_id == bundle.id
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(EvidenceBundleModel)) == 1


def test_failed_bundle_retries_without_saving(db):
    factory, incident = db
    job = jobs.create_job(incident, InvestigationRequest())
    claim = jobs.claim_job(job.id, "worker")
    instant = claim.evaluation_time
    failed = EvidenceBundle(incident_id=incident, service="payment-service", namespace="aegis-apps",
        window_start=instant-timedelta(minutes=15), window_end=instant, collection_started_at=instant,
        collection_completed_at=instant, status="failed")
    jobs.finish_job(claim, failed)
    assert jobs.get_job(job.id).status == "retrying"
    with factory() as s:
        assert s.get(EvidenceBundleModel, failed.id) is None


def test_broker_failure_confirm_gap_and_crash(db, monkeypatch):
    """Exercise real AMQP confirms and process death using a private routing key."""
    import subprocess
    import sys
    import pika
    from app.integrations.rabbitmq import RabbitMQClient
    from app.integrations.rabbitmq_topology import EXCHANGE_NAME
    from app.services.job_runner import publish

    if os.getenv("DAY12_TEST_BROKER") != "1":
        pytest.skip("Requires local RabbitMQ and disposable test queue")
    factory, incident = db
    with monkeypatch.context() as isolated:
        isolated.setenv("RABBITMQ_HOST", "127.0.0.1")
        isolated.setenv("RABBITMQ_PORT", "1")
        with pytest.raises(pika.exceptions.AMQPConnectionError):
            with RabbitMQClient().channel():
                pass
        job = jobs.create_job(incident, InvestigationRequest())
    with RabbitMQClient().channel() as ch:
        ch.confirm_delivery()
        queue = ch.queue_declare(queue="", arguments={"x-expires": 60000}).method.queue
        ch.queue_bind(queue, EXCHANGE_NAME, routing_key=queue)
        first = jobs.claim_event()
        first.routing_key = queue + ".absent"
        with pytest.raises(pika.exceptions.UnroutableError):
            publish(ch, first)
        jobs.finish_event(first, False)
        with factory.begin() as s:
            row = s.get(jobs.Event, first.id)
            assert row.published_at is None and row.last_error
            row.available_at = jobs.now(s)
            row.routing_key = queue
        confirmed = jobs.claim_event()
        publish(ch, confirmed)
        # Simulate publisher loss in the confirmation-to-commit gap.
        with factory.begin() as s:
            s.get(jobs.Event, first.id).publish_lease_expires_at = jobs.now(s)-timedelta(seconds=1)
        replay = jobs.claim_event()
        publish(ch, replay)
        jobs.finish_event(replay, True)

        # A separate process claims the job then exits with an unacked AMQP delivery.
        child = """
import os, sys
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.core.database import get_database_url
from app.integrations.rabbitmq import RabbitMQClient
from app.repositories import investigation_jobs as jobs
from app.services.job_runner import message_job_id
engine = create_engine(get_database_url(), connect_args={'options': '-csearch_path='+sys.argv[2]})
factory = sessionmaker(engine, expire_on_commit=False)
jobs.get_session_factory = lambda: factory
with RabbitMQClient().channel() as ch:
    method, props, body = ch.basic_get(sys.argv[1], auto_ack=False)
    assert jobs.claim_job(message_job_id(body), 'crashing-worker')
    os._exit(17)
"""
        with factory() as s:
            schema = s.scalar(text("select current_schema()"))
        result = subprocess.run([sys.executable, "-c", child, queue, schema], timeout=30)
        assert result.returncode == 17
        with factory.begin() as s:
            row = s.get(jobs.Job,job.id)
            assert row.status == "running"
            row.lease_expires_at = jobs.now(s)-timedelta(seconds=1)
        jobs.recover()
        assert jobs.get_job(job.id).status == "retrying"
        deliveries = []
        for _ in range(2):
            # Through port-forwarding the broker may need a heartbeat timeout
            # before it observes a process crash and requeues its delivery.
            import time
            deadline = time.monotonic() + 150
            while True:
                method, props, body = ch.basic_get(queue, auto_ack=False)
                if method is not None:
                    break
                assert time.monotonic() < deadline, "Timed out waiting for broker redelivery"
                ch.connection.sleep(0.5)
            assert props.message_id == str(first.id) and message_job_id(body) == job.id
            deliveries.append(method.redelivered)
            assert jobs.claim_job(job.id, "early") is None
            ch.basic_ack(method.delivery_tag)
        assert any(deliveries)

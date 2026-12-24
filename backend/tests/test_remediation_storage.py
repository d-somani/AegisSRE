from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError

from test_async_jobs import db
from test_remediation_planner import sources
from app.main import app
from app.models.diagnosis import DiagnosisModel
from app.models.evidence import EvidenceBundleModel
from app.models.incident import IncidentModel
from app.models.remediation import RemediationPlanModel
from app.repositories.postgres_evidence_repository import PostgresEvidenceRepository
from app.services.remediation_service import RemediationService, get_remediation_service
from app.services.remediation_inputs import SourceError
from app.services import remediation_catalog as catalog


def saved_sources(db, kind="downstream_service_failure"):
    factory, incident_id = db
    incident, report, bundle = sources(kind)
    incident.id = incident_id
    report.incident_id = bundle.incident_id = incident_id
    with factory.begin() as session:
        model = session.get(IncidentModel, incident_id)
        model.service = incident.service
        model.starts_at = incident.starts_at
        session.add(PostgresEvidenceRepository._to_model(bundle))
        session.flush()
        session.add(DiagnosisModel(id=report.id, incident_id=incident_id, evidence_bundle_id=bundle.id,
            rules_version=report.rules_version, outcome=report.outcome, report=report.model_dump(mode="json"),
            created_at=report.created_at))
    return RemediationService(factory), incident_id, report, bundle


def snapshot(factory):
    with factory() as session:
        # Exact serialized row snapshots for every prior table; no raw data printed.
        tables = ("incidents", "evidence_bundles", "diagnoses", "ai_diagnoses", "investigation_jobs", "outbox_events")
        return {table: session.execute(text(f"SELECT row_to_json(t)::text FROM {table} t ORDER BY id")).scalars().all()
                for table in tables}


def test_create_repeat_read_cache_and_versions(db, monkeypatch):
    service, incident, report, _ = saved_sources(db)
    before = snapshot(service.factory())
    first, created = service.create(incident, report.id)
    assert created and first.status == "review_only"
    with patch("app.services.remediation_service.plan", side_effect=AssertionError("Replanned cached input")):
        repeat, created = service.create(incident, report.id)
        assert not created and repeat == first
        assert service.get(incident, first.id) == first
        with pytest.raises(LookupError):
            service.create(uuid4(), report.id)
    monkeypatch.setattr(catalog, "PLANNER_VERSION", "999")
    other, created = service.create(incident, report.id)
    assert created and other.id != first.id
    assert service.get(incident, first.id) == first
    assert snapshot(service.factory()) == before


def test_concurrent_independent_sessions(db):
    service, incident, report, _ = saved_sources(db)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda _: service.create(incident, report.id), range(4)))
    assert len({result.id for result, _ in results}) == 1
    assert sum(created for _, created in results) == 1
    with service.factory()() as session:
        assert session.scalar(select(func.count()).select_from(RemediationPlanModel)) == 1


def test_alert_state_changes_plan_identity(db):
    service, incident, report, _ = saved_sources(db, "container_oom")
    first, _ = service.create(incident, report.id)
    assert first.status == "proposed"
    with service.factory().begin() as session:
        session.get(IncidentModel, incident).alert_status = "resolved"
    second, created = service.create(incident, report.id)
    assert created and second.id != first.id and second.status == "review_only"
    assert service.get(incident, first.id).observed_alert_status == "firing"


def test_failed_insert_rolls_back_and_can_retry(db):
    service, incident, report, _ = saved_sources(db)
    before = snapshot(service.factory())
    def fail(conn, cursor, statement, *args):
        if statement.startswith("INSERT INTO remediation_plans"):
            raise OperationalError(None, None, Exception("PRIVATE_SENTINEL"))
    engine = service.factory().kw["bind"]
    event.listen(engine, "before_cursor_execute", fail)
    try:
        with pytest.raises(OperationalError):
            service.create(incident, report.id)
    finally:
        event.remove(engine, "before_cursor_execute", fail)
    assert snapshot(service.factory()) == before
    assert service.create(incident, report.id)[1]


@pytest.mark.parametrize("corruption", ["report_id", "bundle_owner", "metadata_rules", "deep_payload"])
def test_corrupt_ownership_or_contract_is_not_persisted(db, corruption):
    service, incident, report, bundle = saved_sources(db)
    with service.factory().begin() as session:
        diagnosis = session.get(DiagnosisModel, report.id)
        payload = dict(diagnosis.report)
        if corruption == "report_id":
            payload["id"] = str(uuid4())
            diagnosis.report = payload
        if corruption == "metadata_rules":
            diagnosis.rules_version = "999:slow_ms=1000"
        if corruption == "bundle_owner":
            # A legitimate second incident provides a real cross-incident FK.
            original = session.get(IncidentModel, incident)
            data = {column.name: getattr(original, column.name) for column in IncidentModel.__table__.columns}
            other = uuid4()
            data.update(id=other, fingerprint=str(other))
            session.add(IncidentModel(**data))
            session.flush()
            session.get(EvidenceBundleModel, bundle.id).incident_id = other
        if corruption == "deep_payload":
            nested = []
            for _ in range(20):
                nested = [nested]
            session.get(EvidenceBundleModel, bundle.id).items = nested
    with pytest.raises((SourceError, LookupError)):
        service.create(incident, report.id)
    with service.factory()() as session:
        assert session.scalar(select(func.count()).select_from(RemediationPlanModel)) == 0


def test_api_status_body_ownership_storage_and_no_side_effects(db, monkeypatch):
    import httpx
    import subprocess
    from app.integrations.kubernetes_client import KubernetesClient
    from app.integrations.rabbitmq import RabbitMQClient
    from app.integrations.ollama import Ollama
    service, incident, report, _ = saved_sources(db)
    app.dependency_overrides[get_remediation_service] = lambda: service
    def forbidden(*args, **kwargs):
        raise AssertionError("Planner endpoint performed external I/O")
    # ASGI test transport is in-process. Block actual network transports.
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    monkeypatch.setattr(KubernetesClient, "from_environment", forbidden)
    monkeypatch.setattr(RabbitMQClient, "channel", forbidden)
    monkeypatch.setattr(Ollama, "generate", forbidden)
    before = snapshot(service.factory())
    try:
        client = TestClient(app)
        path = f"/api/v1/incidents/{incident}/diagnoses/{report.id}/remediation-plans"
        first = client.post(path)
        assert first.status_code == 201
        assert client.post(path, json={}).json() == first.json()
        assert client.post(path).status_code == 200
        assert client.get(first.headers["Location"]).json() == first.json()
        assert client.get(first.headers["Location"].replace(str(incident), str(uuid4()))).status_code == 404
        assert client.post(path.replace(str(incident), str(uuid4()))).status_code == 404
        assert client.post(path.replace(str(report.id), "bad")).status_code == 422
        for field in ("command", "namespace", "service", "parameters", "execute", "ai_result"):
            assert client.post(path, json={field: "PRIVATE_SENTINEL"}).status_code == 422
        original_create = service.create
        service.create = Mock(side_effect=OperationalError(None, None, Exception("PRIVATE_SENTINEL")))
        response = client.post(path)
        assert response.status_code == 503 and "PRIVATE_SENTINEL" not in response.text
        service.create = original_create
        assert snapshot(service.factory()) == before
        # A new service instance reads durable data without planner invocation.
        with patch("app.services.remediation_service.plan", side_effect=AssertionError("GET replanned")):
            assert RemediationService(service.factory()).get(incident, UUID(first.json()["id"])).id
    finally:
        app.dependency_overrides.clear()


def test_database_constraints_and_parent_restriction(db):
    service, incident, report, _ = saved_sources(db)
    result, _ = service.create(incident, report.id)
    factory = service.factory()
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            row = session.get(RemediationPlanModel, result.id)
            row.status = "approved"
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            session.execute(text("UPDATE remediation_plans SET report='[]'::jsonb"))
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            session.execute(text("UPDATE remediation_plans SET fingerprint='bad'"))
    with pytest.raises(IntegrityError):
        with factory.begin() as session:
            session.delete(session.get(DiagnosisModel, report.id))
    assert service.get(incident, result.id) == result


def test_insufficient_plan_is_persisted(db):
    service, incident, report, _ = saved_sources(db, "insufficient")
    result, created = service.create(incident, report.id)
    assert created and result.status == "insufficient_evidence"
    assert service.get(incident, result.id) == result


def test_corrupt_cached_plan_is_rejected_without_replanning(db):
    service, incident, report, _ = saved_sources(db)
    result, _ = service.create(incident, report.id)
    with service.factory().begin() as session:
        row = session.get(RemediationPlanModel, result.id)
        payload = dict(row.report)
        payload["fingerprint"] = "a" * 64
        row.report = payload
    with patch("app.services.remediation_service.plan", side_effect=AssertionError("Replanned corrupt cache")):
        with pytest.raises(SourceError):
            service.create(incident, report.id)
        with pytest.raises(SourceError):
            service.get(incident, result.id)


def test_invalid_catalog_returns_sanitized_503_and_old_plan_remains_readable(db, monkeypatch):
    service, incident, report, _ = saved_sources(db)
    result, _ = service.create(incident, report.id)
    app.dependency_overrides[get_remediation_service] = lambda: service
    monkeypatch.setattr(catalog, "RUNBOOKS", {"container_oom": ("missing",)})
    try:
        response = TestClient(app).post(
            f"/api/v1/incidents/{incident}/diagnoses/{report.id}/remediation-plans")
        assert response.status_code == 503
        assert service.get(incident, result.id) == result
    finally:
        app.dependency_overrides.clear()

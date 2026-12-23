from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import event, func, select
from sqlalchemy.exc import OperationalError

from test_async_jobs import db
from test_diagnosis import bundle, failure, log, NOW
from app.main import app
from app.models.diagnosis import DiagnosisModel
from app.repositories.postgres_evidence_repository import PostgresEvidenceRepository
from app.services.diagnosis_service import DiagnosisService, get_diagnosis_service


def saved(db):
    factory, incident = db
    b=bundle([failure(),log()])
    b.incident_id=incident
    with factory.begin() as s:
        s.add(PostgresEvidenceRepository._to_model(b))
    return factory, incident, b


def test_storage_concurrency_version_ownership(db):
    factory, incident,b=saved(db)
    service=DiagnosisService(factory)
    with ThreadPoolExecutor(2) as pool:
        results=list(pool.map(lambda _:service.create(incident,b.id),range(2)))
    assert results[0][0].id==results[1][0].id
    assert sum(r[1] for r in results)==1
    assert service.get(incident,results[0][0].id)==results[0][0]
    assert service.create(incident,b.id,threshold=2000)[0].id!=results[0][0].id
    with pytest.raises(LookupError):
        service.create(uuid4(),b.id)
    with pytest.raises(LookupError):
        service.get(uuid4(),results[0][0].id)
    with factory() as s:
        assert s.scalar(select(func.count()).select_from(DiagnosisModel))==2
        original=s.get(PostgresEvidenceRepository._to_model(b).__class__,b.id)
        assert original.items==[i.model_dump(mode="json") for i in b.items]


def test_api_and_failed_write(db):
    factory, incident,b=saved(db)
    service=DiagnosisService(factory)
    app.dependency_overrides[get_diagnosis_service]=lambda:service
    client=TestClient(app)
    path=f"/api/v1/incidents/{incident}/evidence/{b.id}/diagnoses"
    def fail(*args):
        if args[2].startswith("INSERT INTO diagnoses"):
            raise OperationalError(None,None,Exception("SENSITIVE_SENTINEL"))
    try:
        event.listen(factory.kw["bind"],"before_cursor_execute",fail)
        r=client.post(path)
        assert r.status_code==503 and "SENSITIVE_SENTINEL" not in r.text
        event.remove(factory.kw["bind"],"before_cursor_execute",fail)
        r=client.post(path)
        assert r.status_code==201
        assert client.post(path).status_code==200
        assert client.get(r.headers["Location"]).json()==r.json()
        assert client.post(path.replace(str(b.id),str(uuid4()))).status_code==404
        assert client.post(path.replace(str(b.id),"bad")).status_code==422
    finally:
        app.dependency_overrides.clear()

from datetime import datetime, timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.database import get_session_factory
from app.models.diagnosis import DiagnosisModel
from app.models.evidence import EvidenceBundleModel
from app.models.incident import IncidentModel
from app.repositories.postgres_evidence_repository import PostgresEvidenceRepository
from app.schemas.diagnosis import DiagnosisReport
from app.services.diagnosis_engine import analyze, RULES_VERSION, SLOW_THRESHOLD_MS


class DiagnosisService:
    def __init__(self, session_factory=None):
        self.session_factory = session_factory

    def factory(self):
        return self.session_factory or get_session_factory()

    def create(self, incident_id, bundle_id, threshold=SLOW_THRESHOLD_MS, rules=RULES_VERSION):
        version = f"{rules}:slow_ms={threshold:g}"
        with self.factory()() as session:
            incident = session.get(IncidentModel, incident_id)
            # Read ownership columns first, keeping the potentially large JSONB
            # payload out of the repeat-request path.
            bundle_incident = session.scalar(select(EvidenceBundleModel.incident_id).where(
                EvidenceBundleModel.id == bundle_id,
            ))
            if incident is None or bundle_incident != incident_id:
                raise LookupError("Evidence not found")
            # Ownership is checked before the cache lookup. Repeated requests
            # return the persisted report without normalizing or analyzing JSON.
            existing = session.scalar(select(DiagnosisModel).where(
                DiagnosisModel.evidence_bundle_id == bundle_id,
                DiagnosisModel.rules_version == version,
            ))
            if existing is not None:
                return DiagnosisReport.model_validate(existing.report), False
            model = session.get(EvidenceBundleModel, bundle_id)
            bundle = PostgresEvidenceRepository._to_schema(model)
            started = incident.starts_at
        result = analyze(bundle, started, threshold)
        report = DiagnosisReport(id=uuid4(), incident_id=incident_id, evidence_bundle_id=bundle_id,
            rules_version=version, created_at=datetime.now(timezone.utc), window_start=bundle.window_start,
            window_end=bundle.window_end, collection_time=bundle.collection_completed_at, **result)
        with self.factory().begin() as session:
            inserted = session.scalar(insert(DiagnosisModel).values(
                id=report.id, incident_id=incident_id, evidence_bundle_id=bundle_id, rules_version=version,
                created_at=report.created_at, outcome=report.outcome, report=report.model_dump(mode="json")
            ).on_conflict_do_nothing(constraint="uq_diagnosis_bundle_rules").returning(DiagnosisModel.id))
            stored = session.scalar(select(DiagnosisModel).where(
                DiagnosisModel.evidence_bundle_id == bundle_id, DiagnosisModel.rules_version == version))
            return DiagnosisReport.model_validate(stored.report), inserted is not None

    def get(self, incident_id, diagnosis_id):
        with self.factory()() as session:
            model = session.get(DiagnosisModel, diagnosis_id)
            if model is None or model.incident_id != incident_id:
                raise LookupError("Diagnosis not found")
            return DiagnosisReport.model_validate(model.report)


def get_diagnosis_service():
    return DiagnosisService()

"""Only read existing sources and persist one immutable plan. No external I/O."""
from datetime import datetime, timezone
from uuid import uuid4

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.database import get_session_factory
from app.models.diagnosis import DiagnosisModel
from app.models.evidence import EvidenceBundleModel
from app.models.incident import IncidentModel
from app.models.remediation import RemediationPlanModel as StoredPlan
from app.repositories.postgres_evidence_repository import PostgresEvidenceRepository
from app.schemas.diagnosis import DiagnosisReport
from app.schemas.remediation import RemediationPlan
from app.services import remediation_catalog as catalog
from app.services.remediation_inputs import SourceError, canonical, digest, prepare
from app.services.remediation_planner import plan


class RemediationService:
    def __init__(self, session_factory=None):
        self.session_factory = session_factory

    def factory(self):
        return self.session_factory or get_session_factory()

    @staticmethod
    def _read(row):
        try:
            result = RemediationPlan.model_validate_json(canonical(row.report, catalog.MAX_PLAN_BYTES))
            fields = ("id", "incident_id", "diagnosis_id", "evidence_bundle_id", "status",
                      "planner_version", "catalog_version", "catalog_digest", "fingerprint", "created_at")
            if any(getattr(result, field) != getattr(row, field) for field in fields):
                raise SourceError()
            return result
        except (ValidationError, ValueError, TypeError) as exc:
            raise SourceError() from exc

    def create(self, incident_id, diagnosis_id):
        catalog.validate_catalog()
        # Shared source locks hold the ownership tuple stable through the
        # short, bounded pure computation and INSERT. There are no network calls.
        with self.factory().begin() as session:
            incident = session.get(IncidentModel, incident_id, with_for_update={"read": True})
            diagnosis = session.get(DiagnosisModel, diagnosis_id, with_for_update={"read": True})
            if incident is None or diagnosis is None or diagnosis.incident_id != incident_id:
                raise LookupError()
            bundle_model = session.get(EvidenceBundleModel, diagnosis.evidence_bundle_id,
                                       with_for_update={"read": True})
            if bundle_model is None or bundle_model.incident_id != incident_id:
                raise LookupError()
            try:
                raw_source = dict(diagnosis.report)
                raw_source.pop("created_at", None)
                source_digest = digest(raw_source, 65536)
                # Reject malformed nested values before Pydantic touches the payload.
                canonical(bundle_model.items)
                report = DiagnosisReport.model_validate(diagnosis.report)
                bundle = PostgresEvidenceRepository._to_schema(bundle_model)
                if ((report.id, report.incident_id, report.evidence_bundle_id, report.rules_version, report.outcome)
                        != (diagnosis.id, diagnosis.incident_id, diagnosis.evidence_bundle_id,
                            diagnosis.rules_version, diagnosis.outcome)):
                    raise SourceError()
                data = prepare(incident, report, bundle, source_digest)
                existing = session.scalar(select(StoredPlan).where(
                    StoredPlan.diagnosis_id == diagnosis_id, StoredPlan.fingerprint == data["fingerprint"]))
                if existing is not None:
                    if existing.incident_id != incident_id or existing.evidence_bundle_id != bundle.id:
                        raise SourceError()
                    return self._read(existing), False
                body = plan(incident, report, bundle, data)
                result = RemediationPlan(**body.model_dump(), id=uuid4(), created_at=datetime.now(timezone.utc))
                canonical(result.model_dump(), catalog.MAX_PLAN_BYTES)
            except (ValidationError, ValueError, TypeError, AttributeError, KeyError) as exc:
                # Never expose stored payloads or a validation error containing them.
                raise SourceError() from exc
            inserted = session.scalar(insert(StoredPlan).values(
                id=result.id, incident_id=incident_id, diagnosis_id=diagnosis_id, evidence_bundle_id=bundle.id,
                status=result.status, planner_version=result.planner_version, catalog_version=result.catalog_version,
                catalog_digest=result.catalog_digest, fingerprint=result.fingerprint,
                report=result.model_dump(mode="json"), created_at=result.created_at,
            ).on_conflict_do_nothing(constraint="uq_remediation_source_fingerprint").returning(StoredPlan.id))
            winner = session.scalar(select(StoredPlan).where(
                StoredPlan.diagnosis_id == diagnosis_id, StoredPlan.fingerprint == result.fingerprint))
            return self._read(winner), inserted is not None

    def get(self, incident_id, plan_id):
        with self.factory()() as session:
            row = session.get(StoredPlan, plan_id)
            if row is None or row.incident_id != incident_id:
                raise LookupError()
            return self._read(row)


def get_remediation_service():
    return RemediationService()

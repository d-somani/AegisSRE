import os
from datetime import datetime,timezone
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.core.database import get_session_factory
from app.models.ai_diagnosis import AIDiagnosisModel as Stored
from app.models.evidence import EvidenceBundleModel
from app.repositories.postgres_evidence_repository import PostgresEvidenceRepository
from app.schemas.ai_diagnosis import AIReport
from app.services.diagnosis_service import DiagnosisService
from app.services.ai_context import context,fingerprint,validate_selection,VERSIONS
from app.integrations.ollama import Ollama,AIUnavailable,MODEL


class AIDiagnosisService:
    def __init__(self,factory=None,adapter=None,config=None):
        self.factory=factory or get_session_factory()
        self.adapter=adapter
        self.config=config if config is not None else {
            "enabled":os.getenv("AI_ENABLED","false").lower()=="true",
            "url":os.getenv("OLLAMA_URL","http://ollama.aegis-system.svc.cluster.local:11434"),
            "digest":os.getenv("OLLAMA_MODEL_DIGEST",""),
            "runtime":os.getenv("OLLAMA_RUNTIME_VERSION",""),
            "model":MODEL,"num_ctx":2048,"num_predict":384,"temperature":0,
        }

    def create(self,incident_id,source_id):
        source=DiagnosisService(self.factory).get(incident_id,source_id)
        def fallback(reason):
            # Transient failures are never persisted as successful model output.
            return AIReport(mode="deterministic_fallback",reason=reason,source=source),False
        if not self.config["enabled"]:
            return fallback("disabled")
        if source.outcome=="insufficient_evidence":
            return fallback("insufficient_evidence")
        with self.factory() as session:
            bundle=session.get(EvidenceBundleModel,source.evidence_bundle_id)
            if bundle is None or bundle.incident_id!=incident_id:
                raise LookupError()
            saved=PostgresEvidenceRepository._to_schema(bundle)
        try:
            data=context(source,saved)
        except ValueError:
            return fallback("context_unavailable")
        identity=fingerprint(data,self.config)
        with self.factory() as session:
            existing=session.scalar(select(Stored).where(Stored.source_id==source_id,Stored.fingerprint==identity))
            if existing:
                return AIReport.model_validate(existing.report),False
        # Every database session has closed before entering the inference slot.
        try:
            adapter=self.adapter or Ollama(self.config["url"],self.config["digest"],self.config["runtime"])
            selection=validate_selection(adapter.generate(data),data)
        except AIUnavailable as exc:
            return fallback(str(exc))
        except ValueError:
            return fallback("unsupported_selection")
        report=AIReport(id=uuid4(),mode="ai_assisted",reason="validated",source=source,
            selection=selection,checks=selection.next_check_ids,model=MODEL,digest=self.config["digest"],
            versions=VERSIONS,runtime=self.config["runtime"],
            suggestions=[{
                "inspect_failed_span":"Inspect the selected failed request spans.",
                "inspect_correlated_log":"Inspect error logs for the selected request.",
                "compare_latency_traffic":"Compare business latency with observed traffic.",
                "review_oom_termination":"Review matching container termination and memory measurements.",
                "review_readiness":"Review readiness evidence for the selected workload.",
            }[check] for check in selection.next_check_ids],
            fingerprint=identity,created_at=datetime.now(timezone.utc))
        with self.factory.begin() as session:
            inserted=session.scalar(insert(Stored).values(id=report.id,source_id=source_id,
                incident_id=incident_id,fingerprint=identity,model=MODEL,digest=report.digest,
                report=report.model_dump(mode="json"),created_at=report.created_at)
                .on_conflict_do_nothing(constraint="uq_ai_source_config").returning(Stored.id))
            stored=session.scalar(select(Stored).where(Stored.source_id==source_id,Stored.fingerprint==identity))
            return AIReport.model_validate(stored.report),inserted is not None

    def get(self,incident_id,report_id):
        with self.factory() as session:
            stored=session.get(Stored,report_id)
            if stored is None or stored.incident_id!=incident_id:
                raise LookupError()
            return AIReport.model_validate(stored.report)


def get_ai_service():
    return AIDiagnosisService()

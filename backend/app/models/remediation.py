from datetime import datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class RemediationPlanModel(Base):
    __tablename__ = "remediation_plans"
    __table_args__ = (
        UniqueConstraint("diagnosis_id", "fingerprint", name="uq_remediation_source_fingerprint"),
        CheckConstraint("status IN ('proposed', 'review_only', 'insufficient_evidence')", name="ck_remediation_status"),
        CheckConstraint("jsonb_typeof(report) = 'object'", name="ck_remediation_report_object"),
        CheckConstraint("fingerprint ~ '^[a-f0-9]{64}$' AND catalog_digest ~ '^[a-f0-9]{64}$'",
                        name="ck_remediation_digests"),
        Index("ix_remediation_incident_created", "incident_id", "created_at"),
    )
    id: Mapped[UUID] = mapped_column(primary_key=True)
    incident_id: Mapped[UUID] = mapped_column(ForeignKey("incidents.id", ondelete="RESTRICT"))
    diagnosis_id: Mapped[UUID] = mapped_column(ForeignKey("diagnoses.id", ondelete="RESTRICT"))
    evidence_bundle_id: Mapped[UUID] = mapped_column(ForeignKey("evidence_bundles.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(32))
    planner_version: Mapped[str] = mapped_column(String(32))
    catalog_version: Mapped[str] = mapped_column(String(32))
    catalog_digest: Mapped[str] = mapped_column(String(64))
    fingerprint: Mapped[str] = mapped_column(String(64))
    report: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

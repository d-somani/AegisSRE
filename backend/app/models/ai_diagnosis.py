from datetime import datetime
from uuid import UUID
from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped,mapped_column
from app.core.database import Base


class AIDiagnosisModel(Base):
    __tablename__ = "ai_diagnoses"
    __table_args__ = (UniqueConstraint("source_id","fingerprint",name="uq_ai_source_config"),)
    id: Mapped[UUID] = mapped_column(primary_key=True)
    source_id: Mapped[UUID] = mapped_column(ForeignKey("diagnoses.id",ondelete="RESTRICT"))
    incident_id: Mapped[UUID] = mapped_column(ForeignKey("incidents.id",ondelete="RESTRICT"))
    fingerprint: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(128))
    digest: Mapped[str] = mapped_column(String(128))
    report: Mapped[dict] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

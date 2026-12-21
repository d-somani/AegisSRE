from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import (
    String,
    Text,
    DateTime,
    ForeignKey,
    CheckConstraint,
    Index
)

from sqlalchemy.dialects.postgresql import (
    UUID as PG_UUID,
    JSONB
)

from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class EvidenceBundleModel(Base):
    """
    Persistent database representation of
    an evidence collection attempt.
    """

    __tablename__ = "evidence_bundles"

    # Unique identifier for this evidence bundle.
    id: Mapped[UUID] = mapped_column(
        PG_UUID(as_uuid=True),
        primary_key=True
    )

    # Multiple evidence bundles can reference
    # the same incident.
    incident_id: Mapped[UUID | None] = mapped_column(
        PG_UUID(as_uuid=True),
        ForeignKey(
            "incidents.id",
            ondelete="RESTRICT"
        ),
        nullable=True
    )

    # Identify the investigated application.
    service: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    namespace: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    # Complete, partial or failed.
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False
    )

    # Historical observation window.
    window_start: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    window_end: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    # Actual evidence collection timing.
    collection_started_at: Mapped[datetime] = (
        mapped_column(
            DateTime(timezone=True),
            nullable=False
        )
    )

    collection_completed_at: Mapped[datetime] = (
        mapped_column(
            DateTime(timezone=True),
            nullable=False
        )
    )

    # Store the structured evidence items.
    items: Mapped[list[dict[str, Any]]] = (
        mapped_column(
            JSONB,
            nullable=False
        )
    )

    __table_args__ = (

        # Prevent invalid collection statuses.
        CheckConstraint(
            "status IN ('complete', 'partial', 'failed')",
            name="ck_evidence_bundle_status"
        ),

        # The observation window must be valid.
        CheckConstraint(
            "window_end > window_start",
            name="ck_evidence_window"
        ),

        # Collection cannot finish before it starts.
        CheckConstraint(
            "collection_completed_at >= collection_started_at",
            name="ck_evidence_collection_time"
        ),

        # Ensure items contain a JSON array.
        CheckConstraint(
            "jsonb_typeof(items) = 'array'",
            name="ck_evidence_items_array"
        ),

        # Optimize incident evidence retrieval.
        Index(
            "ix_evidence_incident_collected",
            "incident_id",
            "collection_completed_at"
        ),

        # Optimize application evidence retrieval.
        Index(
            "ix_evidence_service_collected",
            "namespace",
            "service",
            "collection_completed_at"
        )
    )
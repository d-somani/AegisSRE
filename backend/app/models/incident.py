# Import Python data types.
from datetime import datetime
from uuid import UUID

# Import SQLAlchemy column types and constraints.
from sqlalchemy import (
    String,
    Text,
    Integer,
    DateTime,
    Uuid,
    UniqueConstraint,
    CheckConstraint
)

# PostgreSQL-specific JSON storage.
from sqlalchemy.dialects.postgresql import JSONB

# SQLAlchemy ORM mapping utilities.
from sqlalchemy.orm import Mapped, mapped_column

# Import the parent class for database models.
from app.core.database import Base


class IncidentModel(Base):
    """
    Represent the incidents table in PostgreSQL.

    Each object of this class corresponds to
    one incident record in the database.
    """

    # Define the actual database table name.
    __tablename__ = "incidents"

    # Define table-level database constraints.
    __table_args__ = (

        # Prevent duplicate alert occurrences.
        UniqueConstraint(
            "fingerprint",
            "starts_at",
            name="uq_incident_occurrence"
        ),

        # An incident must have at least one
        # observed notification.
        CheckConstraint(
            "occurrence_count >= 1",
            name="ck_incident_occurrence_count"
        ),

        # Restrict severity to supported values.
        CheckConstraint(
            "severity IN "
            "('critical', 'warning', 'info', 'unknown')",
            name="ck_incident_severity"
        ),

        # Restrict external alert status.
        CheckConstraint(
            "alert_status IN ('firing', 'resolved')",
            name="ck_incident_alert_status"
        ),

        # Restrict internal incident lifecycle states.
        CheckConstraint(
            "status IN ("
            "'detected', "
            "'investigating', "
            "'awaiting_approval', "
            "'remediating', "
            "'verifying', "
            "'resolved', "
            "'closed', "
            "'escalated'"
            ")",
            name="ck_incident_status"
        ),
    )

    # Unique internal incident identifier.
    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True
    )

    # Identifier provided by Alertmanager.
    fingerprint: Mapped[str] = mapped_column(
        String(128),
        nullable=False
    )

    # Name of the Prometheus alerting rule.
    alert_name: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    # Human-readable incident description.
    title: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    # Affected application or workload.
    service: Mapped[str] = mapped_column(
        Text,
        nullable=False,
        index=True
    )

    # Kubernetes namespace.
    namespace: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    # Application, infrastructure or observability.
    category: Mapped[str] = mapped_column(
        Text,
        nullable=False
    )

    # Normalized severity.
    severity: Mapped[str] = mapped_column(
        String(16),
        nullable=False
    )

    # External monitoring state.
    alert_status: Mapped[str] = mapped_column(
        String(16),
        nullable=False
    )

    # Internal incident management state.
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False
    )

    # Timestamp identifying this alert occurrence.
    starts_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    # Timestamp when AegisSRE created the incident.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        index=True
    )

    # Timestamp of the latest processed notification.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False
    )

    # Resolution timestamp reported by Alertmanager.
    # Nullable because firing alerts are not resolved.
    alert_resolved_at: Mapped[datetime | None] = (
        mapped_column(
            DateTime(timezone=True),
            nullable=True
        )
    )

    # Number of processed alert notifications.
    occurrence_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    # Store dynamic Alertmanager labels as JSON.
    labels: Mapped[dict[str, str]] = mapped_column(
        JSONB,
        nullable=False
    )

    # Store alert descriptions and annotations.
    annotations: Mapped[dict[str, str]] = mapped_column(
        JSONB,
        nullable=False
    )
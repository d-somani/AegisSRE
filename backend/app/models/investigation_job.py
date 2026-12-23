from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
    func,
)

from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class InvestigationJobModel(Base):
    """
    Persistent execution state of an investigation.

    PostgreSQL is the authoritative source of job state.
    RabbitMQ is responsible for delivering the work.
    """

    __tablename__ = "investigation_jobs"

    # Unique identifier for each investigation job.
    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid4,
    )

    # Every investigation belongs to an existing incident.
    # RESTRICT prevents deleting incidents that still
    # have associated investigation jobs.
    incident_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey("incidents.id", ondelete="RESTRICT"),
        nullable=False,
    )

    # Current execution state.
    status: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        default="queued",
        server_default="queued",
    )

    # Number of minutes of telemetry to investigate.
    window_minutes: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
    )

    # Freeze the investigation's evaluation timestamp.
    # Retries should investigate the same historical window.
    evaluation_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
    )

    # Number of times a worker has claimed this job.
    attempt_count: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Maximum permitted execution attempts.
    max_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=3,
        server_default="3",
    )

    # Identity of the worker currently owning the job.
    worker_id: Mapped[str | None] = mapped_column(
        String(128),
        nullable=True,
    )

    # Unique ownership token for the current attempt.
    # Used to prevent stale workers from saving results.
    claim_token: Mapped[UUID | None] = mapped_column(
        Uuid,
        nullable=True,
    )

    # Time after which worker ownership expires.
    lease_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Earliest time at which another attempt may begin.
    next_attempt_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Reference to the final committed evidence bundle.
    # UNIQUE prevents two jobs from sharing one result.
    evidence_bundle_id: Mapped[UUID | None] = mapped_column(
        Uuid,
        ForeignKey(
            "evidence_bundles.id",
            ondelete="RESTRICT",
        ),
        nullable=True,
        unique=True,
    )

    # Store sanitized failure information.
    # Never store passwords or raw sensitive exceptions.
    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Database-generated creation timestamp.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Last modification timestamp.
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    # Timestamp of the first execution attempt.
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Timestamp when the job reaches a terminal state.
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    __table_args__ = (

        # Only allow known execution states.
        CheckConstraint(
            "status IN "
            "('queued', 'running', 'retrying', "
            "'succeeded', 'failed')",
            name="ck_investigation_job_status",
        ),

        # Restrict evidence collection window.
        CheckConstraint(
            "window_minutes BETWEEN 1 AND 60",
            name="ck_investigation_job_window",
        ),

        # Prevent invalid retry counters.
        CheckConstraint(
            "attempt_count >= 0 "
            "AND max_attempts BETWEEN 1 AND 10 "
            "AND attempt_count <= max_attempts",
            name="ck_investigation_job_attempts",
        ),

        # Running jobs must have an active ownership record.
        # Other states must not retain worker ownership.
        CheckConstraint(
            "("
            "status = 'running' "
            "AND worker_id IS NOT NULL "
            "AND claim_token IS NOT NULL "
            "AND lease_expires_at IS NOT NULL"
            ") OR ("
            "status <> 'running' "
            "AND worker_id IS NULL "
            "AND claim_token IS NULL "
            "AND lease_expires_at IS NULL"
            ")",
            name="ck_investigation_job_ownership",
        ),

        # Successful jobs must reference a result.
        CheckConstraint(
            "(status = 'succeeded' "
            "AND evidence_bundle_id IS NOT NULL) "
            "OR (status <> 'succeeded' "
            "AND evidence_bundle_id IS NULL)",
            name="ck_investigation_job_result",
        ),

        # Terminal jobs must have a completion timestamp.
        CheckConstraint(
            "(status IN ('succeeded', 'failed') "
            "AND completed_at IS NOT NULL) "
            "OR (status NOT IN ('succeeded', 'failed') "
            "AND completed_at IS NULL)",
            name="ck_investigation_job_completion",
        ),

        # Retrying jobs must have a scheduled retry time.
        CheckConstraint(
            "(status = 'retrying' "
            "AND next_attempt_at IS NOT NULL) "
            "OR (status <> 'retrying' "
            "AND next_attempt_at IS NULL)",
            name="ck_investigation_job_retry_time",
        ),

        # Efficiently retrieve jobs belonging to an incident.
        Index(
            "ix_investigation_jobs_incident_created",
            "incident_id",
            "created_at",
        ),

        # Efficiently locate expired worker leases.
        Index(
            "ix_investigation_jobs_status_lease",
            "status",
            "lease_expires_at",
        ),

        # Efficiently locate scheduled retries.
        Index(
            "ix_investigation_jobs_status_retry",
            "status",
            "next_attempt_at",
        ),
    )
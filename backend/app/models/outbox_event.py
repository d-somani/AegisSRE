from datetime import datetime
from typing import Any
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
    text,
)

from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class OutboxEventModel(Base):
    """
    Stores events that must be published to RabbitMQ.

    Created in the same PostgreSQL transaction
    as the associated business operation.
    """

    __tablename__ = "outbox_events"

    # Stable event identifier.
    # Repeated publication uses the same event ID.
    id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid4,
    )

    # Associate the event with its investigation job.
    job_id: Mapped[UUID] = mapped_column(
        Uuid,
        ForeignKey(
            "investigation_jobs.id",
            ondelete="RESTRICT",
        ),
        nullable=False,
    )

    # Describes the business event.
    event_type: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    # RabbitMQ routing key used during publication.
    routing_key: Mapped[str] = mapped_column(
        String(128),
        nullable=False,
    )

    # Actual message body.
    # JSONB allows PostgreSQL to store structured JSON.
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB,
        nullable=False,
    )

    # Number of publication attempts.
    publish_attempts: Mapped[int] = mapped_column(
        Integer,
        nullable=False,
        default=0,
        server_default="0",
    )

    # Earliest time the event can be published.
    # Supports delayed retries and backoff.
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    # Publisher ownership token.
    publish_claim_token: Mapped[UUID | None] = mapped_column(
        Uuid,
        nullable=True,
    )

    # Expiration time for publisher ownership.
    publish_lease_expires_at: Mapped[
        datetime | None
    ] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # NULL means publication has not been recorded.
    # Set only after RabbitMQ confirms the message.
    published_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
    )

    # Sanitized information about publication failure.
    last_error: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
    )

    # Event creation timestamp.
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    )

    __table_args__ = (

        # Payload must be a JSON object.
        CheckConstraint(
            "jsonb_typeof(payload) = 'object'",
            name="ck_outbox_payload_object",
        ),

        # Publication attempts cannot be negative.
        CheckConstraint(
            "publish_attempts >= 0",
            name="ck_outbox_publish_attempts",
        ),

        # Ownership token and expiration must either
        # both exist or both be absent.
        CheckConstraint(
            "(publish_claim_token IS NULL "
            "AND publish_lease_expires_at IS NULL) "
            "OR (publish_claim_token IS NOT NULL "
            "AND publish_lease_expires_at IS NOT NULL)",
            name="ck_outbox_publish_ownership",
        ),

        # Published events cannot remain claimed.
        CheckConstraint(
            "published_at IS NULL "
            "OR publish_claim_token IS NULL",
            name="ck_outbox_published_ownership",
        ),

        # Retrieve all events associated with a job.
        Index(
            "ix_outbox_events_job_id",
            "job_id",
        ),

        # Partial index containing only unpublished events.
        Index(
            "ix_outbox_events_pending",
            "available_at",
            "created_at",
            postgresql_where=text(
                "published_at IS NULL"
            ),
        ),
    )
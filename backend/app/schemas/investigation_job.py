from datetime import datetime
from enum import Enum
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class InvestigationJobStatus(str, Enum):
    """
    Valid execution states for an investigation job.

    Inheriting from str allows these values to be
    serialized naturally into JSON.
    """

    QUEUED = "queued"
    RUNNING = "running"
    RETRYING = "retrying"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class InvestigationJob(BaseModel):
    """
    Public API representation of an investigation job.

    Internal ownership information, such as claim tokens,
    is intentionally excluded from the API response.
    """

    # Allow conversion from SQLAlchemy model attributes.
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    incident_id: UUID

    status: InvestigationJobStatus

    window_minutes: int
    evaluation_time: datetime

    attempt_count: int
    max_attempts: int

    evidence_bundle_id: UUID | None = None
    last_error: str | None = None

    created_at: datetime
    updated_at: datetime

    started_at: datetime | None = None
    completed_at: datetime | None = None

    next_attempt_at: datetime | None = None

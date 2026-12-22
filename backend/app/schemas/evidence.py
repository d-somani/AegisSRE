from enum import Enum
from typing import Any
from uuid import UUID, uuid4

from pydantic import (
    BaseModel,
    Field,
    AwareDatetime
)


class EvidenceSource(str, Enum):
    """
    Supported evidence providers.
    """

    PROMETHEUS = "prometheus"
    LOKI = "loki"
    KUBERNETES = "kubernetes"
      # Distributed traces and span evidence.
    JAEGER = "jaeger"

class EvidenceStatus(str, Enum):
    """
    Outcome of an individual evidence query.
    """

    SUCCESS = "success"
    FAILED = "failed"


class CollectionStatus(str, Enum):
    """
    Overall outcome of evidence collection.
    """

    COMPLETE = "complete"
    PARTIAL = "partial"
    FAILED = "failed"


class EvidenceItem(BaseModel):
    """
    Represents the result of one evidence query.
    """

    # Unique identity for referencing evidence.
    id: UUID = Field(default_factory=uuid4)

    # System from which evidence was collected.
    source: EvidenceSource

    # Human-readable evidence category.
    name: str

    # Whether the query succeeded.
    status: EvidenceStatus

    # When the evidence was collected.
    collected_at: AwareDatetime

    # Actual structured evidence.
    data: Any = None

    # Controlled error description, if applicable.
    error: str | None = None


class EvidenceBundle(BaseModel):
    """
    Groups evidence for one investigation attempt.
    """

    id: UUID = Field(default_factory=uuid4)

    # Optional link to an existing incident.
    incident_id: UUID | None = None

    # Application being investigated.
    service: str

    namespace: str

    # Historical observation window.
    window_start: AwareDatetime
    window_end: AwareDatetime

    # Actual collection timing.
    collection_started_at: AwareDatetime
    collection_completed_at: AwareDatetime

    # Overall collection result.
    status: CollectionStatus

    # Individual query results.
    items: list[EvidenceItem] = Field(
        default_factory=list
    )
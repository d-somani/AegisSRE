from datetime import datetime
from uuid import UUID

from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.incident_repository import IncidentRepository
from app.schemas.evidence import EvidenceBundle
from app.services.evidence_service import EvidenceService


class IncidentNotFoundError(Exception):
    """The requested incident does not exist."""


class UnsupportedTargetError(Exception):
    """The incident is outside the supported investigation targets."""


class InvestigationService:
    """Collect and persist evidence for an existing incident."""

    def __init__(
        self,
        incident_repository: IncidentRepository,
        evidence_service: EvidenceService,
        evidence_repository: EvidenceRepository,
    ) -> None:
        self.incident_repository = incident_repository
        self.evidence_service = evidence_service
        self.evidence_repository = evidence_repository

    def investigate(
        self,
        incident_id: UUID,
        window_minutes: int = 15,
        evaluation_time: datetime | None = None,
    ) -> EvidenceBundle:
        bundle = self.collect(incident_id, window_minutes, evaluation_time)
        return self.evidence_repository.save(bundle)

    def collect(
        self, incident_id: UUID, window_minutes: int = 15, evaluation_time: datetime | None = None,
    ) -> EvidenceBundle:
        """Collect evidence for the incident over the requested observation window."""
        # Reject invalid observation windows before database or external API operations.
        if not 1 <= window_minutes <= 60:
            raise ValueError("Window must be between 1 and 60 minutes")

        incident = self.incident_repository.get(incident_id)
        if incident is None:
            raise IncidentNotFoundError(f"Incident {incident_id} was not found")

        if incident.namespace != "aegis-apps" or incident.service not in {
            "payment-service", "order-service"
        }:
            raise UnsupportedTargetError("Unsupported incident service or namespace")

        # Collect outside the repository sessions, then save every outcome.
        bundle = self.evidence_service.collect(
            service=incident.service,
            namespace=incident.namespace,
            incident_id=incident_id,
            window_minutes=window_minutes,
            evaluation_time=evaluation_time,
        )
        return bundle

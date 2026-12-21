from abc import ABC, abstractmethod
from uuid import UUID

from app.schemas.evidence import EvidenceBundle


class EvidenceRepository(ABC):
    """
    Defines the contract for evidence persistence.

    The investigation service depends on this
    abstraction rather than a specific database.
    """

    @abstractmethod
    def save(
        self,
        bundle: EvidenceBundle
    ) -> EvidenceBundle:
        """
        Persist a new evidence bundle.
        """
        raise NotImplementedError

    @abstractmethod
    def get(
        self,
        bundle_id: UUID
    ) -> EvidenceBundle | None:
        """
        Retrieve one evidence bundle by its ID.

        Return None if it does not exist.
        """
        raise NotImplementedError

    @abstractmethod
    def list_by_incident(
        self,
        incident_id: UUID,
        limit: int = 20,
        offset: int = 0
    ) -> list[EvidenceBundle]:
        """
        Retrieve historical evidence associated
        with a particular incident.
        """
        raise NotImplementedError
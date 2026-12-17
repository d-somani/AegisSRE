
from abc import ABC, abstractmethod
from datetime import datetime
from threading import Lock
from typing import Callable
from uuid import UUID

from app.schemas.incident import Incident


class IncidentRepository(ABC):
    """
    Define the contract that incident repositories
    must implement.

    Our future PostgreSQL repository will implement
    the same interface.
    """

    @abstractmethod
    def upsert(
        self,
        incident: Incident,
        merge: Callable[[Incident], Incident]
    ) -> tuple[Incident, bool]:

        """
        Atomically create or update an incident.

        Return:
            incident: The stored incident.
            bool: True if a new incident was created.
        """

        raise NotImplementedError

    @abstractmethod
    def get(self, incident_id: UUID) -> Incident | None:

        # Return one incident by its internal identifier.
        raise NotImplementedError

    @abstractmethod
    def list_all(self) -> list[Incident]:

        # Return all stored incidents.
        raise NotImplementedError


class InMemoryIncidentRepository(IncidentRepository):
    """
    Temporary repository backed by Python dictionaries.

    Suitable for development and unit testing.
    Not suitable for durable production storage.
    """

    def __init__(self):

        # Main storage indexed by Incident ID.
        self._incidents: dict[UUID, Incident] = {}

        # Secondary index for alert deduplication.
        self._occurrence_index: dict[
            tuple[str, datetime], UUID
        ] = {}

        # Protect shared data from concurrent updates.
        self._lock = Lock()

    def upsert(
        self,
        incident: Incident,
        merge: Callable[[Incident], Incident]
    ) -> tuple[Incident, bool]:

        # A fingerprint can appear in multiple incidents
        # if the alert fires again at a different time.
        occurrence_key = (
            incident.fingerprint,
            incident.starts_at
        )

        # Protect the complete read-modify-write sequence.
        with self._lock:

            existing_id = self._occurrence_index.get(
                occurrence_key
            )

            # Update an existing incident.
            if existing_id is not None:

                # Use a copy to protect stored mutable data.
                existing = self._incidents[
                    existing_id
                ].model_copy(deep=True)

                # Apply business logic supplied by the service.
                updated = merge(existing)

                self._incidents[existing_id] = (
                    updated.model_copy(deep=True)
                )

                return updated, False

            # No matching occurrence exists.
            # Store the new incident.
            self._incidents[incident.id] = (
                incident.model_copy(deep=True)
            )

            # Register the deduplication index.
            self._occurrence_index[
                occurrence_key
            ] = incident.id

            return incident.model_copy(deep=True), True

    def get(self, incident_id: UUID) -> Incident | None:

        # Protect the read operation.
        with self._lock:

            incident = self._incidents.get(incident_id)

            # Return a defensive copy so external code
            # cannot accidentally mutate stored data.
            if incident is not None:

                return incident.model_copy(deep=True)

            return None

    def list_all(self) -> list[Incident]:

        # Create a consistent snapshot of stored incidents.
        with self._lock:

            incidents = [
                incident.model_copy(deep=True)
                for incident in self._incidents.values()
            ]

        # Sort outside the lock to reduce lock duration.
        return sorted(
            incidents,
            key=lambda incident: incident.created_at,
            reverse=True
        )

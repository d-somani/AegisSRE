# Import the PostgreSQL implementation of our
# incident repository interface.
from app.repositories.postgres_incident_repository import (
    PostgresIncidentRepository
)

# Import our existing incident business service.
from app.services.incident_service import IncidentService


# Create a shared repository instance.
#
# The repository no longer stores incidents in memory.
# It creates database sessions when performing operations.
_repository = PostgresIncidentRepository()


# Inject the PostgreSQL repository into our
# existing business service.
_incident_service = IncidentService(_repository)


def get_incident_service() -> IncidentService:
    """
    Provide the incident service to FastAPI endpoints.

    The API layer does not need to know which
    database implementation is being used.
    """

    return _incident_service
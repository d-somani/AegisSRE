
from app.repositories.incident_repository import (
    InMemoryIncidentRepository
)

from app.services.incident_service import (
    IncidentService
)


# Create one shared repository instance for this process.
#
# If we created a new repository for every HTTP request,
# previously stored incidents would disappear from view.
_repository = InMemoryIncidentRepository()


# Inject the repository into our business service.
_incident_service = IncidentService(_repository)


def get_incident_service() -> IncidentService:
    """
    FastAPI dependency provider.

    Routes can request an IncidentService without
    constructing its dependencies themselves.
    """

    return _incident_service


from collections import Counter
from typing import Annotated
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    Query
)

from app.core.dependencies import get_incident_service

from app.core.enums import Severity, AlertStatus

from app.schemas.incident import Incident

from app.services.incident_service import IncidentService


router = APIRouter(
    prefix="/api/v1/incidents",
    tags=["Incidents"]
)


# Reusable dependency annotation.
ServiceDependency = Annotated[
    IncidentService,
    Depends(get_incident_service)
]


@router.get("", response_model=list[Incident])
def list_incidents(

    service: ServiceDependency,

    # Optional incident filters.
    severity: Severity | None = None,

    alert_status: AlertStatus | None = None,

    # Basic pagination controls.
    limit: int = Query(default=50, ge=1, le=200),

    offset: int = Query(default=0, ge=0)
):
    """
    Retrieve incidents with filtering and pagination.
    """

    incidents = service.list_incidents()

    # Apply optional severity filter.
    if severity is not None:

        incidents = [
            incident for incident in incidents
            if incident.severity == severity
        ]

    # Apply optional external alert-state filter.
    if alert_status is not None:

        incidents = [
            incident for incident in incidents
            if incident.alert_status == alert_status
        ]

    # Return only the requested page.
    return incidents[offset:offset + limit]


@router.get("/summary")
def incident_summary(service: ServiceDependency):
    """
    Return incident statistics for a future dashboard.
    """

    incidents = service.list_incidents()

    # Count incidents grouped by severity.
    severity_counts = Counter(
        incident.severity.value
        for incident in incidents
    )

    # Count incidents grouped by internal lifecycle status.
    status_counts = Counter(
        incident.status.value
        for incident in incidents
    )

    # Count external monitoring states separately.
    alert_status_counts = Counter(
        incident.alert_status.value
        for incident in incidents
    )

    return {
        "total_incidents": len(incidents),
        "by_severity": dict(severity_counts),
        "by_status": dict(status_counts),
        "by_alert_status": dict(alert_status_counts)
    }


@router.get(
    "/{incident_id}",
    response_model=Incident
)
def get_incident(

    # FastAPI validates the UUID in the URL.
    incident_id: UUID,

    service: ServiceDependency
):
    """
    Retrieve a particular incident.
    """

    incident = service.get_incident(incident_id)

    if incident is None:

        # Return HTTP 404 if the incident does not exist.
        raise HTTPException(
            status_code=404,
            detail="Incident not found"
        )

    return incident


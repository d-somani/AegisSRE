from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.dependencies import (
    get_evidence_repository,
    get_incident_repository,
    investigation_context,
)
from app.integrations.http_client import IntegrationError
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.incident_repository import IncidentRepository
from app.schemas.evidence import EvidenceBundle
from app.schemas.investigation import InvestigationRequest
from app.services.investigation_service import IncidentNotFoundError, UnsupportedTargetError


router = APIRouter(prefix="/api/v1/incidents", tags=["Investigations"])

IncidentRepositoryDependency = Annotated[IncidentRepository, Depends(get_incident_repository)]
EvidenceRepositoryDependency = Annotated[EvidenceRepository, Depends(get_evidence_repository)]


@router.post("/{incident_id}/investigate", response_model=EvidenceBundle,
             status_code=status.HTTP_201_CREATED)
def investigate_incident(
    incident_id: UUID,
    payload: InvestigationRequest,
    incident_repository: IncidentRepositoryDependency,
):
    """Trigger an investigation and persist its evidence."""
    # Check existence before opening external clients.
    if incident_repository.get(incident_id) is None:
        raise HTTPException(status_code=404, detail="Incident not found")

    try:
        with investigation_context() as service:
            return service.investigate(
                incident_id=incident_id,
                window_minutes=payload.window_minutes,
                evaluation_time=payload.evaluation_time,
            )
    except IncidentNotFoundError as exc:
        raise HTTPException(status_code=404, detail="Incident not found") from exc
    except UnsupportedTargetError as exc:
        raise HTTPException(status_code=422, detail="Unsupported investigation target") from exc
    except IntegrationError as exc:
        raise HTTPException(status_code=503, detail="Investigation integration unavailable") from exc


@router.get("/{incident_id}/evidence", response_model=list[EvidenceBundle])
def list_incident_evidence(
    incident_id: UUID,
    incident_repository: IncidentRepositoryDependency,
    evidence_repository: EvidenceRepositoryDependency,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
):
    """Retrieve paginated evidence history."""
    if incident_repository.get(incident_id) is None:
        raise HTTPException(status_code=404, detail="Incident not found")
    return evidence_repository.list_by_incident(incident_id=incident_id, limit=limit, offset=offset)


@router.get("/{incident_id}/evidence/{bundle_id}", response_model=EvidenceBundle)
def get_incident_evidence(
    incident_id: UUID,
    bundle_id: UUID,
    evidence_repository: EvidenceRepositoryDependency,
):
    """Retrieve a particular evidence bundle belonging to this incident."""
    bundle = evidence_repository.get(bundle_id)
    if bundle is None or bundle.incident_id != incident_id:
        raise HTTPException(status_code=404, detail="Evidence bundle not found")
    return bundle

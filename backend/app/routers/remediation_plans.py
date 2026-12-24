from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.exc import SQLAlchemyError

from app.schemas.remediation import PlanRequest, RemediationPlan
from app.services.remediation_catalog import CatalogError
from app.services.remediation_inputs import SourceError
from app.services.remediation_service import RemediationService, get_remediation_service

router = APIRouter(prefix="/api/v1/incidents", tags=["Remediation planning"])
Service = Annotated[RemediationService, Depends(get_remediation_service)]


@router.post("/{incident_id}/diagnoses/{diagnosis_id}/remediation-plans", response_model=RemediationPlan,
             response_model_exclude_unset=True,
             responses={201: {"description": "New immutable plan"}, 409: {"description": "Corrupt saved source"}})
def create(incident_id: UUID, diagnosis_id: UUID, response: Response, service: Service,
           payload: PlanRequest | None = None):
    """Build a plan for review. Every step is non-executable and unauthorized."""
    try:
        result, created = service.create(incident_id, diagnosis_id)
    except LookupError as exc:
        raise HTTPException(404, "Source not found") from exc
    except SourceError as exc:
        raise HTTPException(409, "Saved source cannot be safely interpreted") from exc
    except (SQLAlchemyError, CatalogError) as exc:
        raise HTTPException(503, "Planning temporarily unavailable") from exc
    response.status_code = 201 if created else 200
    response.headers["Location"] = f"/api/v1/incidents/{incident_id}/remediation-plans/{result.id}"
    return result


@router.get("/{incident_id}/remediation-plans/{plan_id}", response_model=RemediationPlan,
            response_model_exclude_unset=True)
def get(incident_id: UUID, plan_id: UUID, service: Service):
    try:
        return service.get(incident_id, plan_id)
    except LookupError as exc:
        raise HTTPException(404, "Plan not found") from exc
    except SourceError as exc:
        raise HTTPException(409, "Saved plan cannot be safely interpreted") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Planning temporarily unavailable") from exc

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Response
from app.schemas.diagnosis import DiagnosisReport
from app.services.diagnosis_service import DiagnosisService, get_diagnosis_service

router = APIRouter(prefix="/api/v1/incidents", tags=["Diagnoses"])
Service = Annotated[DiagnosisService, Depends(get_diagnosis_service)]


@router.post("/{incident_id}/evidence/{bundle_id}/diagnoses", response_model=DiagnosisReport)
def create(incident_id: UUID, bundle_id: UUID, response: Response, service: Service):
    try:
        report, created = service.create(incident_id, bundle_id)
    except LookupError as exc:
        raise HTTPException(404, "Evidence not found") from exc
    response.status_code = 201 if created else 200
    response.headers["Location"] = f"/api/v1/incidents/{incident_id}/diagnoses/{report.id}"
    return report


@router.get("/{incident_id}/diagnoses/{diagnosis_id}", response_model=DiagnosisReport)
def get(incident_id: UUID, diagnosis_id: UUID, service: Service):
    try:
        return service.get(incident_id, diagnosis_id)
    except LookupError as exc:
        raise HTTPException(404, "Diagnosis not found") from exc

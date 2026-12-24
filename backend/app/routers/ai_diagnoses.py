from typing import Annotated
from uuid import UUID
from fastapi import APIRouter,Depends,HTTPException,Response
from app.schemas.ai_diagnosis import AIReport
from app.services.ai_diagnosis_service import AIDiagnosisService,get_ai_service

router=APIRouter(prefix="/api/v1/incidents",tags=["Optional AI analysis"])
Service=Annotated[AIDiagnosisService,Depends(get_ai_service)]


# A synchronous endpoint runs in FastAPI's threadpool, outside its event loop.
@router.post("/{incident_id}/diagnoses/{diagnosis_id}/ai-analysis",response_model=AIReport)
def create(incident_id:UUID,diagnosis_id:UUID,response:Response,service:Service):
    try:
        report,created=service.create(incident_id,diagnosis_id)
    except LookupError as exc:
        raise HTTPException(404,"Diagnosis not found") from exc
    response.status_code=201 if created else 200
    if report.id:
        response.headers["Location"]=f"/api/v1/incidents/{incident_id}/ai-diagnoses/{report.id}"
    return report


@router.get("/{incident_id}/ai-diagnoses/{ai_diagnosis_id}",response_model=AIReport)
def get(incident_id:UUID,ai_diagnosis_id:UUID,service:Service):
    try:
        return service.get(incident_id,ai_diagnosis_id)
    except LookupError as exc:
        raise HTTPException(404,"AI diagnosis not found") from exc

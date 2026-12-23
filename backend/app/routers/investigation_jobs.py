from uuid import UUID

from fastapi import APIRouter, HTTPException, Response

from app.repositories import investigation_jobs as jobs
from app.schemas.investigation import InvestigationRequest
from app.schemas.investigation_job import InvestigationJob
from app.services.investigation_service import IncidentNotFoundError, UnsupportedTargetError

router = APIRouter(prefix="/api/v1", tags=["Investigation jobs"])


@router.post("/incidents/{incident_id}/investigation-jobs", status_code=202)
def submit(incident_id: UUID, request: InvestigationRequest, response: Response) -> InvestigationJob:
    try:
        job = jobs.create_job(incident_id, request)
    except IncidentNotFoundError as exc:
        raise HTTPException(404, "Incident not found") from exc
    except UnsupportedTargetError as exc:
        raise HTTPException(422, "Unsupported investigation target") from exc
    response.headers["Location"] = f"/api/v1/investigation-jobs/{job.id}"
    return job


@router.get("/investigation-jobs/{job_id}")
def status(job_id: UUID) -> InvestigationJob:
    job = jobs.get_job(job_id)
    if job is None:
        raise HTTPException(404, "Job not found")
    return job

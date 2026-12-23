"""Short PostgreSQL transactions for job ownership and the transactional outbox."""
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import func, or_, select

from app.core.database import get_session_factory
from app.models.incident import IncidentModel
from app.models.investigation_job import InvestigationJobModel as Job
from app.models.outbox_event import OutboxEventModel as Event
from app.repositories.postgres_evidence_repository import PostgresEvidenceRepository
from app.integrations.rabbitmq_topology import INVESTIGATION_ROUTING_KEY
from app.schemas.investigation_job import InvestigationJob
from app.services.investigation_service import IncidentNotFoundError, UnsupportedTargetError


LEASE = timedelta(seconds=90)


def now(session):
    return session.scalar(select(func.clock_timestamp()))


def enqueue(session, job, due):
    session.add(Event(id=uuid4(), job_id=job.id, event_type=INVESTIGATION_ROUTING_KEY,
                      routing_key=INVESTIGATION_ROUTING_KEY, payload={"job_id": str(job.id)},
                      available_at=due))


def create_job(incident_id, request):
    with get_session_factory().begin() as session:
        incident = session.get(IncidentModel, incident_id)
        if incident is None:
            raise IncidentNotFoundError()
        if incident.namespace != "aegis-apps" or incident.service not in {"order-service", "payment-service"}:
            raise UnsupportedTargetError()
        instant = now(session)
        job = Job(id=uuid4(), incident_id=incident_id, window_minutes=request.window_minutes,
                  evaluation_time=request.evaluation_time or instant)
        session.add(job)
        session.flush()
        enqueue(session, job, instant)
        return InvestigationJob.model_validate(job)


def get_job(job_id):
    with get_session_factory()() as session:
        job = session.get(Job, job_id)
        return InvestigationJob.model_validate(job) if job else None


def claim_event():
    with get_session_factory().begin() as session:
        event = session.scalar(select(Event).where(
            Event.published_at.is_(None), Event.available_at <= func.now(),
            or_(Event.publish_claim_token.is_(None), Event.publish_lease_expires_at <= func.now())
        ).order_by(Event.available_at, Event.created_at).limit(1).with_for_update(skip_locked=True))
        if event:
            event.publish_claim_token = uuid4()
            event.publish_lease_expires_at = now(session) + LEASE
            event.publish_attempts += 1
            return event


def finish_event(claim, confirmed):
    with get_session_factory().begin() as session:
        event = session.get(Event, claim.id, with_for_update=True)
        if event.publish_claim_token != claim.publish_claim_token:
            return
        instant = now(session)
        if confirmed:
            event.published_at = instant
            event.last_error = None
        else:
            event.available_at = instant + timedelta(seconds=min(60, 2 ** min(event.publish_attempts, 6)))
            event.last_error = "Broker confirmation unavailable"
        event.publish_claim_token = event.publish_lease_expires_at = None


def claim_job(job_id, worker):
    with get_session_factory().begin() as session:
        job = session.get(Job, job_id, with_for_update=True)
        instant = now(session)
        if not job or job.status not in {"queued", "retrying"}:
            return
        if job.next_attempt_at and job.next_attempt_at > instant:
            return
        job.status = "running"
        job.worker_id = worker
        job.claim_token = uuid4()
        job.attempt_count += 1
        job.updated_at = instant
        job.started_at = job.started_at or instant
        job.next_attempt_at = None
        job.lease_expires_at = instant + LEASE
        return job


def owned(session, claim):
    job = session.get(Job, claim.id, with_for_update=True)
    if job and job.claim_token == claim.claim_token and job.lease_expires_at > now(session):
        return job


def renew(claim):
    with get_session_factory().begin() as session:
        job = owned(session, claim)
        if job:
            job.lease_expires_at = now(session) + LEASE


def release(job, instant):
    job.worker_id = job.claim_token = job.lease_expires_at = None
    job.updated_at = instant


def retry_or_fail(session, job, reason, permanent=False):
    instant = now(session)
    release(job, instant)
    job.last_error = reason
    if permanent or job.attempt_count >= job.max_attempts:
        job.status = "failed"
        job.completed_at = instant
    else:
        job.status = "retrying"
        job.next_attempt_at = instant + timedelta(seconds=5 if job.attempt_count == 1 else 15)
        enqueue(session, job, job.next_attempt_at)


def recover():
    with get_session_factory().begin() as session:
        expired = session.scalars(select(Job).where(
            Job.status == "running", Job.lease_expires_at <= func.now()
        ).limit(10).with_for_update(skip_locked=True))
        for job in expired:
            retry_or_fail(session, job, "Worker lease expired")


def finish_job(claim, bundle=None, permanent=False):
    # Holding the job lock fences stale workers. The bundle and job commit together.
    with get_session_factory().begin() as session:
        job = owned(session, claim)
        if not job:
            return
        if bundle is None or bundle.status == "failed":
            retry_or_fail(session, job, "Invalid investigation target" if permanent else
                          "Evidence collection unavailable", permanent)
            return
        incident = session.get(IncidentModel, job.incident_id)
        if (bundle.incident_id, bundle.service, bundle.namespace) != (
                incident.id, incident.service, incident.namespace):
            raise ValueError("Evidence target mismatch")
        session.add(PostgresEvidenceRepository._to_model(bundle))
        session.flush()
        instant = now(session)
        release(job, instant)
        job.status = "succeeded"
        job.last_error = None
        job.evidence_bundle_id = bundle.id
        job.completed_at = instant

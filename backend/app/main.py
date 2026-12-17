
import logging

from datetime import datetime, timezone

from fastapi import FastAPI

from app.routers import webhooks, incidents


# Configure application logging for the initial backend.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s"
)


# Create the central AegisSRE backend application.
app = FastAPI(

    title="AegisSRE Incident Management API",

    description=(
        "Incident ingestion and management backend "
        "for the AegisSRE autonomous SRE platform."
    ),

    version="0.1.0"
)


# Register webhook endpoints.
app.include_router(webhooks.router)


# Register incident management endpoints.
app.include_router(incidents.router)


@app.get("/")
def root():
    """
    Return basic application information.
    """

    return {
        "service": "aegis-backend",
        "version": "0.1.0",
        "storage": "in-memory"
    }


@app.get("/health")
def health_check():
    """
    Basic process-level health endpoint.

    Later, we will introduce separate readiness checks
    for PostgreSQL and RabbitMQ.
    """

    return {
        "status": "healthy",
        "service": "aegis-backend",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat()
    }

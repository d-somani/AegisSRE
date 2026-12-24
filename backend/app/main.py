# Python logging utilities.
import logging

# Timezone-aware timestamps.
from datetime import datetime, timezone

# FastAPI application and HTTP utilities.
from fastapi import FastAPI, HTTPException, Request

# Return custom JSON responses.
from fastapi.responses import JSONResponse

# SQLAlchemy SQL execution utility.
from sqlalchemy import text

# Database exception classes.
from sqlalchemy.exc import (
    SQLAlchemyError,
    OperationalError,
    InterfaceError,
    TimeoutError
)

# Import the database engine.
from app.core.database import get_engine

# Import all application routers.
from app.routers import (
    webhooks,
    incidents,
    investigations,
)


# Configure backend logging.
logging.basicConfig(
    level=logging.INFO,
    format=(
        "%(asctime)s %(levelname)s "
        "%(name)s %(message)s"
    )
)

logger = logging.getLogger(__name__)


# Single source of truth for the application version.
APP_VERSION = "0.9.0"


# Initialize FastAPI.
app = FastAPI(
    title="AegisSRE Incident Management API",
    description=(
        "Incident ingestion and management backend "
        "for the AegisSRE autonomous SRE platform."
    ),
    version=APP_VERSION
)


# Register all existing routes.
app.include_router(webhooks.router)
app.include_router(incidents.router)
# Register investigation endpoints.
app.include_router(investigations.router)
from app.routers import investigation_jobs
app.include_router(investigation_jobs.router)
from app.routers import diagnoses
app.include_router(diagnoses.router)
from app.routers import ai_diagnoses
app.include_router(ai_diagnoses.router)
from app.routers import remediation_plans
from app.services.remediation_catalog import validate_catalog
validate_catalog()
app.include_router(remediation_plans.router)


# Handle operational database failures.
@app.exception_handler(OperationalError)
@app.exception_handler(InterfaceError)
@app.exception_handler(TimeoutError)
async def database_exception_handler(
    request: Request,
    exc: Exception
):
    """
    Return a controlled response when PostgreSQL
    connectivity or connection allocation fails.
    """

    # Log the failure type without exposing
    # credentials or SQL parameter values.
    logger.error(
        "Database operation unavailable: %s",
        type(exc).__name__
    )

    # Return a retryable HTTP error.
    return JSONResponse(
        status_code=503,
        content={
            "detail": "Database temporarily unavailable"
        }
    )


@app.get("/")
def root():
    """
    Return application metadata.
    """

    return {
        "service": "aegis-backend",
        "version": APP_VERSION,
        "storage": "postgresql"
    }


@app.get("/health")
def health_check():
    """
    Liveness endpoint.

    Checks whether the application process
    can respond to HTTP requests.

    Does not depend on PostgreSQL.
    """

    return {
        "status": "healthy",
        "service": "aegis-backend",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat()
    }


@app.get("/ready")
def readiness_check():
    """
    Readiness endpoint.

    Checks whether the backend can access
    its required incidents and evidence tables.
    """

    try:

        # Obtain a database connection.
        with get_engine().connect() as connection:

            # Verify database and table accessibility.
            #
            # This succeeds even when the incidents
            # table contains zero records.
            connection.execute(
                text(
                    "SELECT id FROM incidents LIMIT 1"
                )
            )

            # Verify that the evidence table is also available.
            connection.execute(
                text("SELECT id FROM evidence_bundles LIMIT 1")
            )

    except (SQLAlchemyError, KeyError, ValueError):

        # Avoid exposing internal database errors.
        logger.warning(
            "Database readiness check failed"
        )

        # Kubernetes treats HTTP 503 as a failed probe.
        raise HTTPException(
            status_code=503,
            detail="Backend is not ready"
        )

    return {
        "status": "ready",
        "database": "available"
    }

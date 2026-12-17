
import logging

from typing import Annotated

from fastapi import APIRouter, Depends

from app.core.dependencies import get_incident_service

from app.schemas.alert import AlertmanagerWebhook

from app.schemas.incident import WebhookResponse

from app.services.incident_service import IncidentService


# Create a logger for webhook processing.
logger = logging.getLogger(__name__)


# Group webhook-related endpoints.
router = APIRouter(
    prefix="/api/v1/webhooks",
    tags=["Webhooks"]
)


@router.post(
    "/alertmanager",
    response_model=WebhookResponse
)
def receive_alertmanager_webhook(

    # FastAPI automatically validates the request body.
    payload: AlertmanagerWebhook,

    # FastAPI retrieves our shared IncidentService
    # by calling the dependency provider.
    service: Annotated[
        IncidentService,
        Depends(get_incident_service)
    ]
):
    """
    Receive and process Alertmanager notifications.
    """

    # Delegate processing to the business service.
    result = service.ingest_webhook(payload)

    # Log processing statistics instead of dumping
    # potentially sensitive incoming payloads.
    logger.info(
        "Webhook processed: received=%s created=%s updated=%s",
        result.received,
        result.created,
        result.updated
    )

    # Return an HTTP 200 response after processing.
    return result

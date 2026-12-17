
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor

from fastapi.testclient import TestClient

from app.main import app

from app.core.dependencies import get_incident_service

from app.repositories.incident_repository import (
    InMemoryIncidentRepository
)

from app.services.incident_service import IncidentService

from app.schemas.alert import AlertmanagerWebhook


def make_payload():
    """
    Return a fresh example notification for each test.
    """

    return {
        "version": "4",
        "receiver": "aegis-agent",
        "status": "firing",

        "alerts": [
            {
                "status": "firing",

                "labels": {
                    "alertname": "ApplicationHighErrorRate",
                    "severity": "critical",
                    "namespace": "aegis-apps",
                    "service": "payment-service"
                },

                "annotations": {
                    "summary": "High error rate"
                },

                "startsAt": "2026-12-16T08:00:00Z",

                "fingerprint": "example123"
            }
        ]
    }


def make_service():
    """
    Use independent storage for each test.
    """

    return IncidentService(
        InMemoryIncidentRepository()
    )


def test_create_incident():

    service = make_service()

    payload = AlertmanagerWebhook.model_validate(
        make_payload()
    )

    result = service.ingest_webhook(payload)

    assert result.created == 1

    assert result.updated == 0

    assert len(service.list_incidents()) == 1


def test_duplicate_alert():

    service = make_service()

    payload = AlertmanagerWebhook.model_validate(
        make_payload()
    )

    first = service.ingest_webhook(payload)

    second = service.ingest_webhook(payload)

    # Duplicate notifications must reuse the incident.
    assert first.incident_ids == second.incident_ids

    assert second.created == 0

    assert second.updated == 1

    incident = service.list_incidents()[0]

    assert incident.occurrence_count == 2


def test_resolved_alert():

    service = make_service()

    payload = make_payload()

    service.ingest_webhook(
        AlertmanagerWebhook.model_validate(payload)
    )

    # Send a resolution for the same alert occurrence.
    payload["status"] = "resolved"

    payload["alerts"][0]["status"] = "resolved"

    payload["alerts"][0]["endsAt"] = (
        "2026-12-16T08:10:00Z"
    )

    service.ingest_webhook(
        AlertmanagerWebhook.model_validate(payload)
    )

    incident = service.list_incidents()[0]

    # External alert status changes.
    assert incident.alert_status.value == "resolved"

    # Internal recovery has not been verified.
    assert incident.status.value == "detected"


def test_new_occurrence():

    service = make_service()

    original = make_payload()

    later = deepcopy(original)

    # Same fingerprint, different occurrence start time.
    later["alerts"][0]["startsAt"] = (
        "2026-12-16T10:00:00Z"
    )

    service.ingest_webhook(
        AlertmanagerWebhook.model_validate(original)
    )

    service.ingest_webhook(
        AlertmanagerWebhook.model_validate(later)
    )

    assert len(service.list_incidents()) == 2


def test_concurrent_duplicate_alerts():

    service = make_service()

    # Submit identical notifications concurrently.
    def submit(_):

        return service.ingest_webhook(
            AlertmanagerWebhook.model_validate(
                make_payload()
            )
        )

    with ThreadPoolExecutor(max_workers=8) as executor:

        results = list(
            executor.map(submit, range(50))
        )

    # Exactly one incident should be created.
    assert sum(result.created for result in results) == 1

    assert len(service.list_incidents()) == 1

    assert service.list_incidents()[0].occurrence_count == 50


def test_delayed_firing_after_resolution():

    service = make_service()

    firing = make_payload()

    resolved = deepcopy(firing)

    resolved["status"] = "resolved"

    resolved["alerts"][0]["status"] = "resolved"

    service.ingest_webhook(
        AlertmanagerWebhook.model_validate(firing)
    )

    service.ingest_webhook(
        AlertmanagerWebhook.model_validate(resolved)
    )

    # A delayed old firing notification arrives.
    service.ingest_webhook(
        AlertmanagerWebhook.model_validate(firing)
    )

    # Do not reopen the same resolved occurrence.
    assert (
        service.list_incidents()[0].alert_status.value
        == "resolved"
    )


def test_webhook_api():

    service = make_service()

    # Replace the application's normal dependency
    # with isolated test storage.
    app.dependency_overrides[
        get_incident_service
    ] = lambda: service

    try:

        with TestClient(app) as client:

            response = client.post(
                "/api/v1/webhooks/alertmanager",
                json=make_payload()
            )

            assert response.status_code == 200

            assert response.json()["created"] == 1

            incidents = client.get(
                "/api/v1/incidents"
            )

            assert incidents.status_code == 200

            assert len(incidents.json()) == 1

    finally:

        # Restore normal dependency behavior.
        app.dependency_overrides.pop(
            get_incident_service,
            None
        )


def test_invalid_webhook():

    with TestClient(app) as client:

        # Missing required fields.
        response = client.post(
            "/api/v1/webhooks/alertmanager",
            json={}
        )

        assert response.status_code == 422

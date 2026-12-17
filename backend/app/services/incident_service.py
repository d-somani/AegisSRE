
from datetime import datetime, timezone
from uuid import uuid4, UUID

from app.core.enums import (
    Severity,
    AlertStatus,
    IncidentStatus
)

from app.schemas.alert import (
    AlertPayload,
    AlertmanagerWebhook
)

from app.schemas.incident import (
    Incident,
    WebhookResponse
)

from app.repositories.incident_repository import (
    IncidentRepository
)


class IncidentService:
    """
    Implement incident management business logic.

    The storage implementation is supplied externally
    through dependency injection.
    """

    def __init__(self, repository: IncidentRepository):

        self.repository = repository

    def _normalize_severity(self, value: str) -> Severity:
        """
        Convert external severity labels into
        supported internal severity values.
        """

        normalized = value.strip().lower()

        try:

            return Severity(normalized)

        except ValueError:

            # Do not silently invent a severity.
            return Severity.UNKNOWN

    def _normalize_alert(
        self,
        alert: AlertPayload
    ) -> Incident:
        """
        Convert one Alertmanager alert into
        our internal incident representation.
        """

        # Use timezone-aware UTC timestamps.
        now = datetime.now(timezone.utc)

        # Some infrastructure alerts identify a Deployment
        # or container instead of a logical service.
        service = (
            alert.labels.get("service")
            or alert.labels.get("deployment")
            or alert.labels.get("container")
            or "unknown"
        )

        alert_name = alert.labels.get(
            "alertname",
            "UnknownAlert"
        )

        # Use the alert summary if one is available.
        title = alert.annotations.get(
            "summary",
            alert_name
        )

        # Alertmanager can include endsAt for firing alerts.
        # Only interpret it as resolution when status
        # explicitly indicates that the alert is resolved.
        resolved_at = None

        if alert.status == AlertStatus.RESOLVED:

            resolved_at = alert.ends_at or now

        return Incident(

            # Generate an independent internal identifier.
            id=uuid4(),

            fingerprint=alert.fingerprint,

            alert_name=alert_name,

            title=title,

            service=service,

            namespace=alert.labels.get(
                "namespace",
                "unknown"
            ),

            category=alert.labels.get(
                "category",
                "unknown"
            ),

            severity=self._normalize_severity(
                alert.labels.get("severity", "unknown")
            ),

            alert_status=alert.status,

            # Even a resolved alert received for the first
            # time has not undergone incident verification.
            status=IncidentStatus.DETECTED,

            starts_at=alert.starts_at.astimezone(
                timezone.utc
            ),

            created_at=now,

            updated_at=now,

            alert_resolved_at=resolved_at,

            occurrence_count=1,

            labels=alert.labels,

            annotations=alert.annotations
        )

    def _merge_alert(
        self,
        existing: Incident,
        incoming: Incident
    ) -> Incident:
        """
        Update an existing alert occurrence.

        Preserve the internal Incident ID and
        investigation lifecycle.
        """

        # Count every notification observation.
        existing.occurrence_count += 1

        existing.updated_at = datetime.now(timezone.utc)

        # If this occurrence is already resolved, ignore
        # delayed firing notifications for the same start time.
        #
        # A genuinely new occurrence should have a new
        # starts_at value.
        if (
            existing.alert_status == AlertStatus.RESOLVED
            and incoming.alert_status == AlertStatus.FIRING
        ):

            return existing

        # Refresh metadata from the incoming notification.
        existing.title = incoming.title

        existing.severity = incoming.severity

        existing.labels = incoming.labels

        existing.annotations = incoming.annotations

        # Update external monitoring status.
        existing.alert_status = incoming.alert_status

        if incoming.alert_status == AlertStatus.RESOLVED:

            # Preserve the first observed resolution time.
            if existing.alert_resolved_at is None:

                existing.alert_resolved_at = (
                    incoming.alert_resolved_at
                )

        # Deliberately do not mark the internal incident
        # as resolved just because its alert has cleared.
        #
        # Recovery verification will be implemented later.

        return existing

    def ingest_webhook(
        self,
        payload: AlertmanagerWebhook
    ) -> WebhookResponse:
        """
        Process every alert in an incoming notification.
        """

        created = 0
        updated = 0
        incident_ids = []

        for alert in payload.alerts:

            # Convert external data to our internal model.
            incoming = self._normalize_alert(alert)

            # Atomically insert or update the occurrence.
            incident, is_created = self.repository.upsert(
                incoming,
                lambda existing: self._merge_alert(
                    existing,
                    incoming
                )
            )

            if is_created:

                created += 1

            else:

                updated += 1

            incident_ids.append(incident.id)

        return WebhookResponse(
            received=len(payload.alerts),
            created=created,
            updated=updated,
            incident_ids=incident_ids
        )

    def get_incident(
        self,
        incident_id: UUID
    ) -> Incident | None:

        # Delegate data access to the repository.
        return self.repository.get(incident_id)

    def list_incidents(self) -> list[Incident]:

        return self.repository.list_all()

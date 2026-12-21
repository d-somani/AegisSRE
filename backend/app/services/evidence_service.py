import re

from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import UUID

from app.integrations.http_client import IntegrationError

from app.integrations.prometheus import PrometheusClient
from app.integrations.loki import LokiClient
from app.integrations.kubernetes_client import KubernetesClient

from app.schemas.evidence import (
    EvidenceSource,
    EvidenceStatus,
    CollectionStatus,
    EvidenceItem,
    EvidenceBundle
)


class EvidenceService:
    """
    Coordinates evidence collection across
    multiple observability systems.
    """

    ALLOWED_NAMESPACES = {"aegis-apps"}

    def __init__(
        self,
        prometheus: PrometheusClient,
        loki: LokiClient,
        kubernetes: KubernetesClient
    ):

        # Dependency injection makes each integration
        # independently replaceable and testable.
        self.prometheus = prometheus
        self.loki = loki
        self.kubernetes = kubernetes

    def _capture(
        self,
        source: EvidenceSource,
        name: str,
        operation: Callable[[], Any]
    ) -> EvidenceItem:
        """
        Execute an individual evidence query.

        An integration failure should not stop
        the remaining evidence queries.
        """

        try:

            # Execute the supplied function.
            data = operation()

            return EvidenceItem(
                source=source,
                name=name,
                status=EvidenceStatus.SUCCESS,
                collected_at=datetime.now(timezone.utc),
                data=data
            )

        except IntegrationError as exc:

            # Record expected external system failures.
            # Do not fabricate empty successful results.
            return EvidenceItem(
                source=source,
                name=name,
                status=EvidenceStatus.FAILED,
                collected_at=datetime.now(timezone.utc),
                error=str(exc)
            )

    def _collect_logs(
        self,
        query: str,
        start: datetime,
        end: datetime
    ) -> list[dict[str, Any]]:
        """
        Retrieve and normalize Loki log entries.
        """

        streams = self.loki.range_query(
            query=query,
            start=start,
            end=end,
            limit=50
        )

        return self.loki.flatten_logs(streams)

    def collect(
        self,
        service: str,
        namespace: str = "aegis-apps",
        window_minutes: int = 15,
        incident_id: UUID | None = None,
        evaluation_time: datetime | None = None
    ) -> EvidenceBundle:
        """
        Collect evidence for one application.
        """

        # Validate targets before making external calls.
        if namespace not in self.ALLOWED_NAMESPACES:
            raise ValueError("Namespace is not allowed")

        if not re.fullmatch(
            r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?",
            service
        ):
            raise ValueError("Invalid service name")

        # Prevent excessively large historical queries.
        if not 1 <= window_minutes <= 60:
            raise ValueError(
                "Window must be between 1 and 60 minutes"
            )

        collection_started = datetime.now(timezone.utc)

        # Allow investigation of historical incidents.
        end = evaluation_time or collection_started

        if end.utcoffset() is None:
            raise ValueError(
                "Evaluation time must include a timezone"
            )

        end = end.astimezone(timezone.utc)

        if end > collection_started:
            raise ValueError(
                "Evaluation time cannot be in the future"
            )

        start = end - timedelta(minutes=window_minutes)

        items: list[EvidenceItem] = []

        # ==============================
        # PROMETHEUS EVIDENCE
        # ==============================

        metric_queries = self.prometheus.service_queries(
            service,
            namespace
        )

        for name, query in metric_queries.items():

            # Capture every metric independently.
            items.append(
                self._capture(
                    source=EvidenceSource.PROMETHEUS,
                    name=name,
                    operation=lambda q=query: (
                        self.prometheus.instant_query(
                            query=q,
                            evaluation_time=end
                        )
                    )
                )
            )

        # Collect historical error-rate samples.
        # This helps distinguish a short spike
        # from a sustained application failure.
        items.append(
            self._capture(
                source=EvidenceSource.PROMETHEUS,
                name="error_rate_history",
                operation=lambda: (
                    self.prometheus.range_query(
                        query=metric_queries["error_rate"],
                        start=start,
                        end=end,
                        step=15
                    )
                )
            )
        )

        # ==============================
        # LOKI EVIDENCE
        # ==============================

        log_queries = self.loki.service_queries(
            service,
            namespace
        )

        for name, query in log_queries.items():

            items.append(
                self._capture(
                    source=EvidenceSource.LOKI,
                    name=name,
                    operation=lambda q=query: (
                        self._collect_logs(
                            query=q,
                            start=start,
                            end=end
                        )
                    )
                )
            )

        # ==============================
        # KUBERNETES EVIDENCE
        # ==============================

        # Kubernetes queries return current state,
        # not historical state at evaluation_time.
        items.append(
            self._capture(
                source=EvidenceSource.KUBERNETES,
                name="current_pods",
                operation=lambda: (
                    self.kubernetes.get_pods(
                        service,
                        namespace
                    )
                )
            )
        )

        items.append(
            self._capture(
                source=EvidenceSource.KUBERNETES,
                name="current_deployment",
                operation=lambda: (
                    self.kubernetes.get_deployment(
                        service,
                        namespace
                    )
                )
            )
        )

        items.append(
            self._capture(
                source=EvidenceSource.KUBERNETES,
                name="retained_events",
                operation=lambda: (
                    self.kubernetes.get_events(
                        service,
                        namespace
                    )
                )
            )
        )

        # ==============================
        # COLLECTION STATUS
        # ==============================

        successful = sum(
            item.status == EvidenceStatus.SUCCESS
            for item in items
        )

        if successful == len(items):
            status = CollectionStatus.COMPLETE

        elif successful == 0:
            status = CollectionStatus.FAILED

        else:
            status = CollectionStatus.PARTIAL

        # Return a validated evidence bundle.
        return EvidenceBundle(
            incident_id=incident_id,
            service=service,
            namespace=namespace,
            window_start=start,
            window_end=end,
            collection_started_at=collection_started,
            collection_completed_at=datetime.now(
                timezone.utc
            ),
            status=status,
            items=items
        )
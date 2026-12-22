import json
import re

from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from uuid import UUID

from app.integrations.http_client import IntegrationError
from app.integrations.jaeger import JaegerClient
from app.services.trace_analyzer import TraceAnalyzer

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

    # Restrict trace collection to known demo business endpoints.
    BUSINESS_OPERATIONS = {
        "order-service": "POST /checkout",
        "payment-service": "POST /payments",
    }
    MAX_TRACES = 20
    MAX_CORRELATED_TRACES = 5
    SLOW_THRESHOLD_MS = 1000

    def __init__(
        self,
        prometheus: PrometheusClient,
        loki: LokiClient,
        kubernetes: KubernetesClient,
        jaeger: JaegerClient,
    ):
        """Inject all four observability integrations."""
        self.prometheus = prometheus
        self.loki = loki
        self.kubernetes = kubernetes
        self.jaeger = jaeger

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

    def _collect_traces(
        self,
        service: str,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        """Retrieve and analyze business-operation traces."""
        operation = self.BUSINESS_OPERATIONS.get(service)
        if operation is None:
            raise IntegrationError("No trace collection policy for service")

        raw_traces = self.jaeger.search_traces(
            service=service,
            operation=operation,
            start=start,
            end=end,
            limit=self.MAX_TRACES,
        )
        return [
            TraceAnalyzer.analyze(trace, slow_threshold_ms=self.SLOW_THRESHOLD_MS)
            for trace in raw_traces
        ]

    @staticmethod
    def _collect_dependencies(traces: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Aggregate observed dependency edges across traces."""
        observations: dict[tuple[str, str], set[str]] = {}
        for trace in traces:
            for edge in trace["dependencies"]:
                key = (edge["source"], edge["target"])
                observations.setdefault(key, set()).add(trace["trace_id"])

        return [
            {
                "source": source,
                "target": target,
                "observed_trace_count": len(trace_ids),
                "trace_ids": sorted(trace_ids),
            }
            for (source, target), trace_ids in sorted(observations.items())
        ]

    def _collect_correlated_logs(
        self,
        traces: list[dict[str, Any]],
        namespace: str,
        start: datetime,
        end: datetime,
    ) -> list[dict[str, Any]]:
        """Retrieve logs associated with the most recent failed traces."""
        failed_traces = [trace for trace in traces if trace["has_errors"]]
        failed_traces.sort(
            key=lambda trace: max(span["start_time_us"] for span in trace["spans"]),
            reverse=True,
        )

        correlated = []
        for trace in failed_traces[:self.MAX_CORRELATED_TRACES]:
            trace_id = trace["trace_id"]
            query = (
                f'{{namespace={json.dumps(namespace)}}}'
                ' | json'
                ' | __error__=""'
                f' | trace_id={json.dumps(trace_id)}'
            )
            logs = self._collect_logs(query=query, start=start, end=end)
            correlated.append({
                "trace_id": trace_id,
                "log_count": len(logs),
                "logs": logs,
            })
        return correlated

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
        # JAEGER EVIDENCE
        # ==============================

        trace_item = self._capture(
            source=EvidenceSource.JAEGER,
            name="distributed_traces",
            operation=lambda: self._collect_traces(service, start, end),
        )
        items.append(trace_item)

        if trace_item.status == EvidenceStatus.SUCCESS:
            traces = trace_item.data
            items.append(self._capture(
                source=EvidenceSource.JAEGER,
                name="service_dependencies",
                operation=lambda: self._collect_dependencies(traces),
            ))
            items.append(self._capture(
                source=EvidenceSource.LOKI,
                name="trace_correlated_logs",
                operation=lambda: self._collect_correlated_logs(traces, namespace, start, end),
            ))
        else:
            # Both derived items require a successful trace query.
            for source, name in [
                (EvidenceSource.JAEGER, "service_dependencies"),
                (EvidenceSource.LOKI, "trace_correlated_logs"),
            ]:
                items.append(EvidenceItem(
                    source=source,
                    name=name,
                    status=EvidenceStatus.FAILED,
                    collected_at=datetime.now(timezone.utc),
                    error="Required distributed trace evidence is unavailable",
                ))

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

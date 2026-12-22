import os
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager

from app.integrations.http_client import HTTPClient
from app.integrations.jaeger import JaegerClient
from app.integrations.kubernetes_client import KubernetesClient
from app.integrations.loki import LokiClient
from app.integrations.prometheus import PrometheusClient
from app.repositories.evidence_repository import EvidenceRepository
from app.repositories.incident_repository import IncidentRepository
from app.repositories.postgres_evidence_repository import PostgresEvidenceRepository
from app.services.evidence_service import EvidenceService
from app.services.investigation_service import InvestigationService

# Import the PostgreSQL implementation of our
# incident repository interface.
from app.repositories.postgres_incident_repository import (
    PostgresIncidentRepository
)

# Import our existing incident business service.
from app.services.incident_service import IncidentService


# Create a shared repository instance.
#
# The repository no longer stores incidents in memory.
# It creates database sessions when performing operations.
_repository = PostgresIncidentRepository()
_evidence_repository = PostgresEvidenceRepository()


# Inject the PostgreSQL repository into our
# existing business service.
_incident_service = IncidentService(_repository)


def get_incident_service() -> IncidentService:
    """
    Provide the incident service to FastAPI endpoints.

    The API layer does not need to know which
    database implementation is being used.
    """

    return _incident_service


def get_incident_repository() -> IncidentRepository:
    """Provide the existing incident repository."""
    return _repository


def get_evidence_repository() -> EvidenceRepository:
    """Provide the PostgreSQL evidence repository."""
    return _evidence_repository


@contextmanager
def investigation_context() -> Iterator[InvestigationService]:
    """
    Manage the lifecycle of investigation integrations.
    """

    # Local defaults use Kubernetes port-forwarding.
    prometheus_url = os.getenv(
        "PROMETHEUS_URL",
        "http://127.0.0.1:19090",
    )

    loki_url = os.getenv(
        "LOKI_URL",
        "http://127.0.0.1:13100",
    )

    jaeger_url = os.getenv(
        "JAEGER_URL",
        "http://127.0.0.1:16686",
    )

    in_cluster = (
        os.getenv(
            "KUBERNETES_IN_CLUSTER",
            "false",
        ).lower() == "true"
    )

    # ExitStack automatically closes initialized clients,
    # including when an investigation raises an exception.
    with ExitStack() as stack:

        prom_http = stack.enter_context(
            HTTPClient(prometheus_url)
        )

        loki_http = stack.enter_context(
            HTTPClient(loki_url)
        )

        jaeger_http = stack.enter_context(
            HTTPClient(jaeger_url)
        )

        kubernetes = stack.enter_context(
            KubernetesClient.from_environment(
                in_cluster=in_cluster
            )
        )

        # Inject all four integrations.
        evidence_service = EvidenceService(
            prometheus=PrometheusClient(prom_http),
            loki=LokiClient(loki_http),
            kubernetes=kubernetes,
            jaeger=JaegerClient(jaeger_http),
        )

        # Reuse our existing PostgreSQL repositories.
        yield InvestigationService(
            incident_repository=_repository,
            evidence_repository=_evidence_repository,
            evidence_service=evidence_service,
        )

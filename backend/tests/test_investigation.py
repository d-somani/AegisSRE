from datetime import datetime, timedelta, timezone
from uuid import uuid4
from unittest.mock import Mock

import pytest

from app.repositories.incident_repository import IncidentRepository
from app.repositories.evidence_repository import EvidenceRepository

from app.schemas.evidence import (
    EvidenceBundle,
    CollectionStatus
)

from app.services.evidence_service import EvidenceService

from app.services.investigation_service import (
    InvestigationService,
    IncidentNotFoundError,
    UnsupportedTargetError
)


@pytest.fixture
def dependencies():
    """
    Create fresh mock dependencies for every test.

    This prevents one test from affecting another.
    """

    incident_repo = Mock(spec=IncidentRepository)
    evidence_repo = Mock(spec=EvidenceRepository)
    collector = Mock(spec=EvidenceService)

    service = InvestigationService(
        incident_repository=incident_repo,
        evidence_repository=evidence_repo,
        evidence_service=collector
    )

    return service, incident_repo, evidence_repo, collector


@pytest.mark.parametrize(
    "window_minutes",
    [-1, 0, 61, 120]
)
def test_invalid_window(dependencies, window_minutes):
    """
    Invalid windows must be rejected before
    database reads or external API calls.
    """

    service, incident_repo, evidence_repo, collector = dependencies

    with pytest.raises(ValueError):
        service.investigate(
            incident_id=uuid4(),
            window_minutes=window_minutes
        )

    incident_repo.get.assert_not_called()
    collector.collect.assert_not_called()
    evidence_repo.save.assert_not_called()


def test_missing_incident(dependencies):
    """
    A nonexistent incident must not trigger
    evidence collection.
    """

    service, incident_repo, evidence_repo, collector = dependencies

    incident_repo.get.return_value = None

    with pytest.raises(IncidentNotFoundError):
        service.investigate(uuid4())

    collector.collect.assert_not_called()
    evidence_repo.save.assert_not_called()


@pytest.mark.parametrize(
    "namespace,service_name",
    [
        ("kube-system", "payment-service"),
        ("aegis-apps", "unknown-service")
    ]
)
def test_unsupported_target(
    dependencies,
    namespace,
    service_name
):
    """
    Reject applications outside our allowed targets.
    """

    service, incident_repo, evidence_repo, collector = dependencies

    incident_id = uuid4()

    incident_repo.get.return_value = Mock(
        id=incident_id,
        service=service_name,
        namespace=namespace
    )

    with pytest.raises(UnsupportedTargetError):
        service.investigate(incident_id)

    collector.collect.assert_not_called()
    evidence_repo.save.assert_not_called()


@pytest.mark.parametrize(
    "collection_status",
    [
        CollectionStatus.COMPLETE,
        CollectionStatus.PARTIAL,
        CollectionStatus.FAILED
    ]
)
def test_investigation_persists_all_outcomes(
    dependencies,
    collection_status
):
    """
    Every collection outcome must be persisted,
    including partial and failed investigations.
    """

    service, incident_repo, evidence_repo, collector = dependencies

    incident_id = uuid4()

    # Simulate an existing supported incident.
    incident_repo.get.return_value = Mock(
        id=incident_id,
        service="payment-service",
        namespace="aegis-apps"
    )

    now = datetime.now(timezone.utc)

    # Create a controlled bundle to test orchestration.
    # Actual evidence collection is tested separately.
    bundle = EvidenceBundle(
        incident_id=incident_id,
        service="payment-service",
        namespace="aegis-apps",
        window_start=now - timedelta(minutes=15),
        window_end=now,
        collection_started_at=now,
        collection_completed_at=now,
        status=collection_status,
        items=[]
    )

    # Configure the collector to return our bundle.
    collector.collect.return_value = bundle

    # Simulate successful database persistence.
    evidence_repo.save.return_value = bundle

    result = service.investigate(
        incident_id=incident_id,
        window_minutes=15,
        evaluation_time=now
    )

    # Verify the incident lookup.
    incident_repo.get.assert_called_once_with(
        incident_id
    )

    # Verify that all parameters were forwarded correctly.
    collector.collect.assert_called_once_with(
        service="payment-service",
        namespace="aegis-apps",
        incident_id=incident_id,
        window_minutes=15,
        evaluation_time=now
    )

    # Verify that evidence was saved exactly once.
    evidence_repo.save.assert_called_once_with(bundle)

    assert result == bundle
    assert result.status == collection_status
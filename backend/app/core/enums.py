
from enum import Enum


class Severity(str, Enum):
    """
    Define supported incident severity levels.

    Inheriting from str allows these values to be
    conveniently serialized into JSON.
    """

    CRITICAL = "critical"
    WARNING = "warning"
    INFO = "info"
    UNKNOWN = "unknown"


class AlertStatus(str, Enum):
    """
    Represent the state reported by Alertmanager.
    """

    FIRING = "firing"
    RESOLVED = "resolved"


class IncidentStatus(str, Enum):
    """
    Represent our internal incident lifecycle.

    Alert status and incident status are intentionally
    maintained separately.
    """

    DETECTED = "detected"

    INVESTIGATING = "investigating"

    AWAITING_APPROVAL = "awaiting_approval"

    REMEDIATING = "remediating"

    VERIFYING = "verifying"

    RESOLVED = "resolved"

    CLOSED = "closed"

    ESCALATED = "escalated"

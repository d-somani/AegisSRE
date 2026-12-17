
from pydantic import (
    BaseModel,
    Field,
    ConfigDict,
    AwareDatetime
)

from app.core.enums import AlertStatus


class AlertPayload(BaseModel):
    """
    Represent one alert received from Alertmanager.
    """

    # Accept additional Alertmanager fields without
    # rejecting the entire webhook.
    model_config = ConfigDict(extra="ignore")

    # Status of this particular alert.
    status: AlertStatus

    # Kubernetes and application identifying information.
    labels: dict[str, str]

    # Human-readable alert descriptions.
    annotations: dict[str, str] = Field(
        default_factory=dict
    )

    # Alert occurrence start time.
    # AwareDatetime requires timezone information.
    starts_at: AwareDatetime = Field(
        alias="startsAt"
    )

    # Optional alert ending timestamp.
    ends_at: AwareDatetime | None = Field(
        default=None,
        alias="endsAt"
    )

    # Alertmanager-generated identifier.
    fingerprint: str = Field(
        min_length=1,
        max_length=128
    )

    # Link to the system that generated the alert.
    generator_url: str | None = Field(
        default=None,
        alias="generatorURL"
    )


class AlertmanagerWebhook(BaseModel):
    """
    Represent a complete webhook notification.

    One notification may contain multiple alerts.
    """

    model_config = ConfigDict(extra="ignore")

    version: str = "4"

    receiver: str

    # Overall notification status.
    status: AlertStatus

    # Validate every alert in the incoming array.
    alerts: list[AlertPayload] = Field(
        min_length=1,
        max_length=500
    )

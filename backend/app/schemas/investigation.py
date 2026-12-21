from datetime import datetime, timezone

from pydantic import (
    BaseModel,
    Field,
    AwareDatetime,
    ConfigDict,
    field_validator
)


class InvestigationRequest(BaseModel):
    """
    Defines the parameters accepted when
    triggering an incident investigation.
    """

    # Reject unexpected request fields.
    model_config = ConfigDict(extra="forbid")

    # Restrict the observation window.
    window_minutes: int = Field(
        default=15,
        ge=1,
        le=60
    )

    # Optional historical investigation timestamp.
    # AwareDatetime requires timezone information.
    evaluation_time: AwareDatetime | None = None

    @field_validator("evaluation_time")
    @classmethod
    def validate_evaluation_time(
        cls,
        value: datetime | None
    ) -> datetime | None:

        # Reject timestamps in the future.
        if (
            value is not None
            and value > datetime.now(timezone.utc)
        ):
            raise ValueError(
                "Evaluation time cannot be in the future"
            )

        return value
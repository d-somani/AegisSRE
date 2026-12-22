import re
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from app.integrations.http_client import (
    HTTPClient,
    IntegrationError,
)


class JaegerClient:
    """
    Read-only client for the Jaeger HTTP Query API.

    Responsibilities:
    - Retrieve registered services.
    - Retrieve service operations.
    - Search traces within a time window.
    - Retrieve individual traces.
    - Validate external API responses.

    This client does not modify Jaeger data.
    """

    # Prevent excessively large trace searches.
    MAX_TRACE_LIMIT = 100

    # Jaeger supports 64-bit and 128-bit trace IDs.
    TRACE_ID_PATTERN = re.compile(
        r"(?:[0-9a-fA-F]{16}|[0-9a-fA-F]{32})"
    )

    def __init__(self, http_client: HTTPClient):
        # Reuse our existing HTTP client.
        # It already provides timeouts, retries,
        # connection pooling and error handling.
        self.http_client = http_client

    @staticmethod
    def _to_microseconds(value: datetime) -> str:
        """
        Convert a timezone-aware datetime into
        a Unix timestamp measured in microseconds.
        """

        # Reject timestamps without timezone information.
        if value.utcoffset() is None:
            raise ValueError(
                "Timestamp must be timezone-aware"
            )

        # Unix epoch represents January 1, 1970 UTC.
        epoch = datetime(
            1970, 1, 1, tzinfo=timezone.utc
        )

        # Convert the timestamp to UTC before subtraction.
        delta = value.astimezone(timezone.utc) - epoch

        # Use integer arithmetic to avoid floating-point
        # precision loss during timestamp conversion.
        microseconds = (
            delta.days * 86_400 * 1_000_000
            + delta.seconds * 1_000_000
            + delta.microseconds
        )

        return str(microseconds)

    @staticmethod
    def _extract_data(
        response: dict[str, Any],
    ) -> list[Any]:
        """
        Validate the common Jaeger response structure
        and extract its data array.
        """

        # Jaeger can return API-level errors even when
        # the HTTP request itself succeeds.
        if response.get("errors"):
            raise IntegrationError(
                "Jaeger returned query errors"
            )

        data = response.get("data")

        # An empty list is valid: no matching traces.
        # Missing or incorrectly typed data is not valid.
        if not isinstance(data, list):
            raise IntegrationError(
                "Invalid Jaeger response data"
            )

        return data

    def get_services(self) -> list[str]:
        """Retrieve services registered in Jaeger."""

        response = self.http_client.get_json(
            "/api/services"
        )

        data = self._extract_data(response)

        # Validate every returned service name.
        if not all(
            isinstance(service, str) for service in data
        ):
            raise IntegrationError(
                "Invalid Jaeger service list"
            )

        return data

    def get_operations(
        self,
        service: str,
    ) -> list[str]:
        """Retrieve operation names for a service."""

        if not service.strip():
            raise ValueError(
                "Service name cannot be empty"
            )

        # Encode the service name so special characters
        # cannot alter the URL path structure.
        encoded_service = quote(service, safe="")

        response = self.http_client.get_json(
            f"/api/services/{encoded_service}/operations"
        )

        data = self._extract_data(response)

        if not all(
            isinstance(operation, str)
            for operation in data
        ):
            raise IntegrationError(
                "Invalid Jaeger operation list"
            )

        return data

    def search_traces(
        self,
        service: str,
        start: datetime,
        end: datetime,
        operation: str | None = None,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """
        Search for traces associated with a service
        within a bounded observation window.
        """

        if not service.strip():
            raise ValueError(
                "Service name cannot be empty"
            )

        # Convert and validate both timestamps.
        start_us = self._to_microseconds(start)
        end_us = self._to_microseconds(end)

        if start >= end:
            raise ValueError(
                "Start time must be before end time"
            )

        # Restrict investigation windows to one hour.
        if (end - start).total_seconds() > 3600:
            raise ValueError(
                "Trace window cannot exceed one hour"
            )

        # Restrict the number of requested traces.
        if not 1 <= limit <= self.MAX_TRACE_LIMIT:
            raise ValueError(
                "Trace limit must be between 1 and 100"
            )

        # Build query parameters separately from the URL.
        # HTTPX handles query parameter encoding.
        params = {
            "service": service,
            "start": start_us,
            "end": end_us,
            "limit": limit,
        }

        # An operation filter helps exclude health checks
        # and other unrelated monitoring requests.
        if operation is not None:
            if not operation.strip():
                raise ValueError(
                    "Operation cannot be empty"
                )

            params["operation"] = operation

        response = self.http_client.get_json(
            "/api/traces",
            params=params,
        )

        data = self._extract_data(response)

        # Each trace must be represented as an object.
        if not all(
            isinstance(trace, dict) for trace in data
        ):
            raise IntegrationError(
                "Invalid Jaeger trace list"
            )

        return data

    def get_trace(
        self,
        trace_id: str,
    ) -> dict[str, Any]:
        """Retrieve one trace using its unique ID."""

        # Validate the ID before inserting it into a URL.
        if not self.TRACE_ID_PATTERN.fullmatch(trace_id):
            raise ValueError("Invalid trace ID")

        response = self.http_client.get_json(
            f"/api/traces/{trace_id}"
        )

        data = self._extract_data(response)

        # This endpoint should return exactly one trace.
        if len(data) != 1:
            raise IntegrationError(
                "Expected exactly one Jaeger trace"
            )

        trace = data[0]

        if not isinstance(trace, dict):
            raise IntegrationError(
                "Invalid Jaeger trace object"
            )

        # Ensure Jaeger returned the requested trace.
        returned_id = trace.get("traceID")

        if (
            not isinstance(returned_id, str)
            or returned_id.lower() != trace_id.lower()
        ):
            raise IntegrationError(
                "Jaeger returned an unexpected trace ID"
            )

        return trace
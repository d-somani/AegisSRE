import json

from datetime import datetime, timedelta, timezone
from typing import Any

from app.integrations.http_client import (
    HTTPClient,
    IntegrationError
)


class LokiClient:
    """
    Read-only integration for retrieving
    operational logs from Grafana Loki.
    """

    def __init__(self, http_client: HTTPClient):

        # Reuse our existing HTTP client for
        # networking, retries and timeouts.
        self.http_client = http_client

    @staticmethod
    def _to_nanoseconds(value: datetime) -> str:
        """
        Convert a timezone-aware datetime into
        a Unix timestamp in nanoseconds.
        """

        # Reject timestamps without timezone information.
        if value.utcoffset() is None:
            raise ValueError(
                "Timestamp must include a timezone"
            )

        # Define the beginning of Unix time.
        epoch = datetime(
            1970, 1, 1,
            tzinfo=timezone.utc
        )

        # Calculate elapsed time using integer arithmetic
        # to avoid floating-point precision problems.
        delta = value.astimezone(timezone.utc) - epoch

        nanoseconds = (
            delta.days * 86400 * 1_000_000_000
            + delta.seconds * 1_000_000_000
            + delta.microseconds * 1000
        )

        # Loki accepts nanosecond timestamps as strings.
        return str(nanoseconds)

    def range_query(
        self,
        query: str,
        start: datetime,
        end: datetime,
        limit: int = 100
    ) -> list[dict[str, Any]]:
        """
        Retrieve logs within a bounded time window.
        """

        # Validate timezone information first.
        start_ns = self._to_nanoseconds(start)
        end_ns = self._to_nanoseconds(end)

        # Prevent invalid investigation windows.
        if start >= end:
            raise ValueError(
                "Start time must precede end time"
            )

        # Restrict the amount of historical data
        # that an investigation can request.
        if end - start > timedelta(hours=1):
            raise ValueError(
                "Log query window cannot exceed one hour"
            )

        # Prevent excessively large log responses.
        if not 1 <= limit <= 500:
            raise ValueError(
                "Log limit must be between 1 and 500"
            )

        # Request matching logs from Loki.
        response = self.http_client.get_json(
            "/loki/api/v1/query_range",
            params={
                "query": query,
                "start": start_ns,
                "end": end_ns,
                "limit": limit,

                # Retrieve recent matching logs first.
                "direction": "backward"
            }
        )

        # Validate application-level response status.
        if response.get("status") != "success":
            raise IntegrationError(
                "Loki query was unsuccessful"
            )

        data = response.get("data")

        if not isinstance(data, dict):
            raise IntegrationError(
                "Invalid Loki response data"
            )

        # This method supports log streams,
        # not numerical LogQL query results.
        if data.get("resultType") != "streams":
            raise IntegrationError(
                "Unexpected Loki result type"
            )

        result = data.get("result")

        if not isinstance(result, list):
            raise IntegrationError(
                "Invalid Loki query result"
            )

        # Validate the basic structure of each stream.
        for stream in result:

            if not isinstance(stream, dict):
                raise IntegrationError(
                    "Invalid Loki log stream"
                )

            if not isinstance(
                stream.get("stream"), dict
            ):
                raise IntegrationError(
                    "Invalid Loki stream labels"
                )

            if not isinstance(
                stream.get("values"), list
            ):
                raise IntegrationError(
                    "Invalid Loki log entries"
                )

        return result

    def service_queries(
        self,
        service: str,
        namespace: str = "aegis-apps"
    ) -> dict[str, str]:
        """
        Generate standard investigation queries
        for an affected application.
        """

        # Safely quote label values.
        selector = (
            f'service={json.dumps(service)},'
            f'namespace={json.dumps(namespace)}'
        )

        base_query = f"{{{selector}}}"

        return {

            # Retrieve recent application activity.
            "recent_logs": base_query,

            # Find structured error-level logs.
            "error_logs": (
                base_query
                + ' | json | __error__=""'
                + ' | level="ERROR"'
            ),

            # Find requests returning server errors.
            "server_errors": (
                base_query
                + ' | json | __error__=""'
                + ' | status_code >= 500'
                + ' | __error__=""'
            ),

            # Find requests taking over one second.
            "slow_requests": (
                base_query
                + ' | json | __error__=""'
                + ' | duration_ms > 1000'
                + ' | __error__=""'
            )
        }

    def flatten_logs(
        self,
        streams: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """
        Convert multiple Loki streams into a single
        chronological collection of log entries.
        """

        logs = []

        for stream in streams:

            labels = stream["stream"]

            for entry in stream["values"]:

                # Each standard Loki log entry contains
                # a timestamp and a log message.
                if (
                    not isinstance(entry, list)
                    or len(entry) < 2
                    or not isinstance(entry[0], str)
                    or not isinstance(entry[1], str)
                ):
                    raise IntegrationError(
                        "Invalid Loki log entry"
                    )

                timestamp, message = entry[:2]

                # Validate the timestamp before sorting.
                if not timestamp.isdigit():
                    raise IntegrationError(
                        "Invalid Loki log timestamp"
                    )

                try:

                    # Parse structured JSON logs.
                    parsed = json.loads(message)

                except json.JSONDecodeError:

                    # Preserve unstructured log messages.
                    parsed = None

                logs.append({
                    "timestamp_ns": timestamp,
                    "labels": labels.copy(),
                    "message": message,

                    # Preserve structured data when available.
                    "parsed": (
                        parsed
                        if isinstance(parsed, dict)
                        else None
                    )
                })

        # Merge logs from different streams and
        # sort newest entries first.
        logs.sort(
            key=lambda log: int(log["timestamp_ns"]),
            reverse=True
        )

        return logs
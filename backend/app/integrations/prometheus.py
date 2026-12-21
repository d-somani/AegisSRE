import json

from datetime import datetime, timedelta
from typing import Any

from app.integrations.http_client import (
    HTTPClient,
    IntegrationError
)


class PrometheusClient:
    """
    Provides a reusable interface for querying
    Prometheus metrics.

    Network communication is delegated to HTTPClient.
    """

    def __init__(self, http_client: HTTPClient):

        # Dependency injection allows us to supply
        # a real HTTP client or a mock during testing.
        self.http_client = http_client

    def _extract_result(
        self,
        response: dict[str, Any],
        expected_type: str
    ) -> list[dict[str, Any]]:
        """
        Validate the Prometheus response structure
        before returning its time-series results.
        """

        # HTTP 200 alone does not guarantee that
        # Prometheus successfully evaluated the query.
        if response.get("status") != "success":
            raise IntegrationError(
                "Prometheus query was unsuccessful"
            )

        data = response.get("data")

        # Validate the expected response structure.
        if not isinstance(data, dict):
            raise IntegrationError(
                "Invalid Prometheus response data"
            )

        # Instant queries normally return vectors.
        # Range queries return matrices.
        if data.get("resultType") != expected_type:
            raise IntegrationError(
                "Unexpected Prometheus result type"
            )

        result = data.get("result")

        # An empty list is valid and means that
        # no matching time series were returned.
        if not isinstance(result, list):
            raise IntegrationError(
                "Invalid Prometheus result"
            )

        # Every returned series should be an object.
        if not all(
            isinstance(item, dict) for item in result
        ):
            raise IntegrationError(
                "Invalid Prometheus time series"
            )

        return result

    def instant_query(
        self,
        query: str,
        evaluation_time: datetime | None = None
    ) -> list[dict[str, Any]]:
        """
        Evaluate a PromQL expression at one timestamp.
        """

        params = {"query": query}

        # If no timestamp is supplied, Prometheus
        # evaluates the expression at the current time.
        if evaluation_time is not None:

            # Reject timestamps without timezone data.
            if evaluation_time.utcoffset() is None:
                raise ValueError(
                    "Timestamp must include a timezone"
                )

            params["time"] = (
                evaluation_time.isoformat()
            )

        response = self.http_client.get_json(
            "/api/v1/query",
            params=params
        )

        return self._extract_result(
            response,
            expected_type="vector"
        )

    def range_query(
        self,
        query: str,
        start: datetime,
        end: datetime,
        step: int = 15
    ) -> list[dict[str, Any]]:
        """
        Evaluate a PromQL expression repeatedly
        over a bounded time window.
        """

        # Both timestamps must include timezone data.
        if (
            start.utcoffset() is None
            or end.utcoffset() is None
        ):
            raise ValueError(
                "Timestamps must include timezones"
            )

        # Prevent invalid investigation windows.
        if start >= end:
            raise ValueError(
                "Start time must precede end time"
            )

        # Restrict investigation windows to one hour.
        # This reduces expensive Prometheus queries.
        if end - start > timedelta(hours=1):
            raise ValueError(
                "Query window cannot exceed one hour"
            )

        # Restrict evaluation frequency.
        if not 5 <= step <= 300:
            raise ValueError(
                "Step must be between 5 and 300 seconds"
            )

        response = self.http_client.get_json(
            "/api/v1/query_range",
            params={
                "query": query,
                "start": start.isoformat(),
                "end": end.isoformat(),
                "step": step
            }
        )

        return self._extract_result(
            response,
            expected_type="matrix"
        )

    def service_queries(
        self,
        service: str,
        namespace: str = "aegis-apps"
    ) -> dict[str, str]:
        """
        Generate standard investigation queries
        for an affected application.
        """

        # Encode label values as quoted strings.
        # This prevents special characters from
        # breaking the PromQL label selector.
        selector = (
            'job="aegis-apps",'
            f'namespace={json.dumps(namespace)},'
            f'service={json.dumps(service)}'
        )

        # Calculate total requests per second.
        throughput = (
            "sum(rate(http_requests_total"
            f"{{{selector}}}[5m]))"
        )

        # Calculate failed requests per second.
        failed_requests = (
            "sum(rate(http_requests_total"
            f'{{{selector},status_code=~"5.."}}[5m]))'
        )

        # Use zero failed requests only when
        # matching total request data exists.
        #
        # Return no result when traffic is zero,
        # because division by zero is undefined.
        error_rate = (
            f"100 * ({failed_requests} "
            f"or (0 * {throughput})) "
            f"/ ({throughput} > 0)"
        )

        # Calculate estimated 95th percentile latency
        # using the histogram bucket counters.
        p95_latency = (
            "histogram_quantile(0.95, "
            "sum by (le) (rate("
            "http_request_duration_seconds_bucket"
            f"{{{selector}}}[5m])))"
        )

        return {
            "availability": f"up{{{selector}}}",
            "throughput": throughput,
            "error_rate": error_rate,
            "p95_latency": p95_latency
        }
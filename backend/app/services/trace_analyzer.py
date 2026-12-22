from typing import Any
import math
from app.integrations.http_client import IntegrationError


class TraceAnalyzer:
    """
    Converts raw Jaeger traces into structured evidence.

    This class performs deterministic analysis.
    It does not communicate with external systems,
    modify application state or invoke an LLM.
    """

    # Initial safety limit for a single trace.
    MAX_SPANS = 1000
    MAX_EXCEPTION_EVENTS = 5
    MAX_EXCEPTION_MESSAGE_LENGTH = 500
    DEFAULT_SLOW_THRESHOLD_MS = 1000

    @classmethod
    def _extract_exceptions(cls, span: dict[str, Any]) -> list[dict[str, Any]]:
        """Keep selected OpenTelemetry exception fields from Jaeger span events."""
        events = span.get("logs", [])
        if not isinstance(events, list):
            raise IntegrationError("Invalid span events")

        exceptions = []
        for event in events:
            if not isinstance(event, dict):
                raise IntegrationError("Invalid span event")
            fields = cls._tags_to_dict(event.get("fields", []))
            if fields.get("event") != "exception":
                continue
            message = fields.get("exception.message")
            exception_type = fields.get("exception.type")
            timestamp = event.get("timestamp")
            exceptions.append({
                "type": exception_type if isinstance(exception_type, str) else None,
                "message": message[:cls.MAX_EXCEPTION_MESSAGE_LENGTH] if isinstance(message, str) else None,
                "timestamp_us": timestamp if type(timestamp) is int else None,
            })
            if len(exceptions) == cls.MAX_EXCEPTION_EVENTS:
                break
        return exceptions

    @staticmethod
    def _tags_to_dict(
        tags: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """
        Convert Jaeger's list of tags into a dictionary
        for convenient attribute lookup.
        """

        if not isinstance(tags, list):
            raise IntegrationError("Invalid span tags")

        result = {}

        for tag in tags:

            if (
                not isinstance(tag, dict)
                or not isinstance(tag.get("key"), str)
            ):
                raise IntegrationError("Invalid span tag")

            result[tag["key"]] = tag.get("value")

        return result

    @staticmethod
    def _get_http_status(
        tags: dict[str, Any],
    ) -> int | None:
        """
        Support both legacy and newer OpenTelemetry
        HTTP status code attribute names.
        """

        status = tags.get("http.response.status_code")

        if status is None:
            status = tags.get("http.status_code")

        # Reject unexpected types, including booleans.
        if type(status) is int and 100 <= status <= 599:
            return status

        # Some exporters represent status codes as strings.
        if (
            isinstance(status, str)
            and len(status) == 3
            and status.isascii()
            and status.isdigit()
        ):
            value = int(status)

            if 100 <= value <= 599:
                return value

        return None

    @staticmethod
    def _is_error(
        tags: dict[str, Any],
        http_status: int | None,
    ) -> bool:
        """
        Identify failed spans using multiple indicators.
        """

        error = tags.get("error")

        # Jaeger's explicit error marker.
        if error is True:
            return True

        if isinstance(error, str):
            if error.lower() == "true":
                return True

        # OpenTelemetry span status.
        if tags.get("otel.status_code") == "ERROR":
            return True

        # Server-side HTTP failures.
        if http_status is not None:
            if http_status >= 500:
                return True

        return False

    @staticmethod
    def _get_parent_id(
        span: dict[str, Any],
        trace_id: str,
    ) -> str | None:
        """
        Find the parent span belonging to the same trace.
        """

        references = span.get("references", [])

        if not isinstance(references, list):
            raise IntegrationError("Invalid span references")

        for reference in references:

            if not isinstance(reference, dict):
                raise IntegrationError("Invalid span reference")

            # CHILD_OF represents a parent-child relationship.
            if (
                reference.get("refType") == "CHILD_OF"
                and reference.get("traceID") == trace_id
            ):
                parent_id = reference.get("spanID")

                if not isinstance(parent_id, str):
                    raise IntegrationError("Invalid parent span ID")

                return parent_id

        # Root spans normally have no parent.
        return None

    @classmethod
    def normalize_trace(
        cls,
        trace: dict[str, Any],
    ) -> dict[str, Any]:
        """
        Convert a complete Jaeger trace into a
        consistent AegisSRE representation.
        """

        trace_id = trace.get("traceID")
        spans = trace.get("spans")
        processes = trace.get("processes")

        # Validate the top-level response structure.
        if not isinstance(trace_id, str) or not trace_id:
            raise IntegrationError("Invalid trace ID")

        if not isinstance(spans, list) or not spans:
            raise IntegrationError("Invalid trace spans")

        if len(spans) > cls.MAX_SPANS:
            raise IntegrationError("Trace exceeds span limit")

        if not isinstance(processes, dict):
            raise IntegrationError("Invalid trace processes")

        normalized_spans = []

        # Track IDs to detect duplicate span records.
        seen_span_ids = set()

        for span in spans:

            if not isinstance(span, dict):
                raise IntegrationError("Invalid span object")

            span_id = span.get("spanID")
            operation = span.get("operationName")
            process_id = span.get("processID")
            duration = span.get("duration")
            start_time = span.get("startTime")

            # Validate identifiers before processing.
            if (
                not isinstance(span_id, str)
                or not span_id
                or not isinstance(operation, str)
                or not isinstance(process_id, str)
                or span.get("traceID") != trace_id
            ):
                raise IntegrationError("Invalid span identifiers")

            if span_id in seen_span_ids:
                raise IntegrationError("Duplicate span ID")

            seen_span_ids.add(span_id)

            # Jaeger timestamps and durations are
            # represented in microseconds.
            if (
                type(duration) is not int
                or duration < 0
                or type(start_time) is not int
                or start_time < 0
            ):
                raise IntegrationError("Invalid span timing")

            # Resolve processID into the actual service name.
            process = processes.get(process_id)

            if not isinstance(process, dict):
                raise IntegrationError("Unknown span process")

            service = process.get("serviceName")

            if not isinstance(service, str) or not service:
                raise IntegrationError("Invalid span service")

            # Convert tags into a convenient lookup dictionary.
            tags = cls._tags_to_dict(
                span.get("tags", [])
            )

            http_status = cls._get_http_status(tags)

            # Keep only attributes needed for investigation.
            # Avoid copying arbitrary URLs, order IDs,
            # credentials or complete exception stack traces.
            normalized_spans.append({
                "span_id": span_id,
                "parent_span_id": cls._get_parent_id(
                    span,
                    trace_id,
                ),
                "service": service,
                "operation": operation,
                "kind": tags.get("span.kind"),
                "scope": tags.get("otel.scope.name"),
                "start_time_us": start_time,
                "duration_ms": duration / 1000,
                "http_status": http_status,
                "is_error": cls._is_error(
                    tags,
                    http_status,
                ),
                "exceptions": cls._extract_exceptions(span),
            })

        # Jaeger does not guarantee that spans are
        # returned in chronological order.
        normalized_spans.sort(
            key=lambda span: span["start_time_us"]
        )

        # Calculate the overall observed trace time range.
        trace_start = min(
            span["startTime"] for span in spans
        )

        trace_end = max(
            span["startTime"] + span["duration"]
            for span in spans
        )

        # A trace can involve multiple microservices.
        services = sorted({
            span["service"]
            for span in normalized_spans
        })

        return {
            "trace_id": trace_id,
            "services": services,
            "span_count": len(normalized_spans),
            "error_span_count": sum(
                span["is_error"]
                for span in normalized_spans
            ),
            "duration_ms": (
                trace_end - trace_start
            ) / 1000,
            "spans": normalized_spans,
        }

    @staticmethod
    def get_slow_spans(
        spans: list[dict[str, Any]],
        slow_threshold_ms: float = DEFAULT_SLOW_THRESHOLD_MS,
    ) -> list[dict[str, Any]]:
        """
        Return up to five spans exceeding the latency threshold.
        """

        # Reject negative, zero and non-finite thresholds.
        if (
            not math.isfinite(slow_threshold_ms)
            or slow_threshold_ms <= 0
        ):
            raise ValueError(
                "Slow threshold must be positive and finite"
            )

        # Select only genuinely slow spans.
        slow = [
            span for span in spans
            if span["duration_ms"] >= slow_threshold_ms
        ]

        # Return the five slowest qualifying spans.
        return sorted(
            slow,
            key=lambda span: span["duration_ms"],
            reverse=True,
        )[:5]

    @classmethod
    def analyze(
        cls,
        trace: dict[str, Any],
        slow_threshold_ms: float = DEFAULT_SLOW_THRESHOLD_MS,
    ) -> dict[str, Any]:
        """
        Normalize and analyze a distributed trace.
        """

        result = cls.normalize_trace(trace)
        spans = result["spans"]

        # Index spans for O(1) average parent lookup.
        spans_by_id = {
            span["span_id"]: span
            for span in spans
        }

        # Store unique directed dependency edges.
        edges = set()

        for span in spans:

            parent = spans_by_id.get(
                span["parent_span_id"]
            )

            # Incomplete traces may have missing parents.
            if parent is None:
                continue

            # Identify observed synchronous remote calls.
            if (
                parent["kind"] != "client"
                or span["kind"] != "server"
            ):
                continue

            # Ignore internal calls within the same service.
            if parent["service"] == span["service"]:
                continue

            edges.add((
                parent["service"],
                span["service"],
            ))

        return {
            **result,

            "has_errors": result["error_span_count"] > 0,

            "failed_spans": [
                span for span in spans
                if span["is_error"]
            ],

            "slow_spans": cls.get_slow_spans(
                spans,
                slow_threshold_ms,
            ),

            "dependencies": [
                {
                    "source": source,
                    "target": target,
                }
                for source, target in sorted(edges)
            ],
        }

import json

import pytest

from app.integrations.http_client import IntegrationError
from app.services.trace_analyzer import TraceAnalyzer


@pytest.fixture
def raw_trace():
    """
    Synthetic distributed trace.

    Every test receives a fresh trace so changes
    made by one test cannot affect another.
    """

    trace_id = "a" * 32

    def make_span(
        span_id,
        process_id,
        operation,
        kind,
        duration,
        status,
        parent_id=None,
    ):

        # Construct the parent relationship.
        references = []

        if parent_id is not None:
            references.append({
                "refType": "CHILD_OF",
                "traceID": trace_id,
                "spanID": parent_id,
            })

        return {
            "traceID": trace_id,
            "spanID": span_id,
            "processID": process_id,
            "operationName": operation,
            "startTime": 1_000_000,
            "duration": duration,
            "references": references,
            "logs": [],
            "tags": [
                {
                    "key": "span.kind",
                    "value": kind,
                },
                {
                    "key": "http.response.status_code",
                    "value": status,
                },
            ],
        }

    return {
        "traceID": trace_id,
        "processes": {
            "p1": {
                "serviceName": "order-service",
            },
            "p2": {
                "serviceName": "payment-service",
            },
        },
        "spans": [
            make_span(
                "a" * 16,
                "p1",
                "POST",
                "client",
                1_500_000,
                500,
            ),
            make_span(
                "b" * 16,
                "p2",
                "POST /payments",
                "server",
                200_000,
                500,
                "a" * 16,
            ),
            make_span(
                "c" * 16,
                "p2",
                "POST /payments",
                "server",
                180_000,
                500,
                "a" * 16,
            ),
        ],
    }


def test_normalization(raw_trace):

    result = TraceAnalyzer.analyze(raw_trace)

    assert result["span_count"] == 3
    assert result["duration_ms"] == 1500

    assert result["services"] == [
        "order-service",
        "payment-service",
    ]


def test_failed_spans(raw_trace):

    result = TraceAnalyzer.analyze(raw_trace)

    assert result["has_errors"] is True
    assert result["error_span_count"] == 3
    assert len(result["failed_spans"]) == 3


def test_slow_spans(raw_trace):

    result = TraceAnalyzer.analyze(
        raw_trace,
        slow_threshold_ms=1000,
    )

    assert len(result["slow_spans"]) == 1

    assert result["slow_spans"][0][
        "duration_ms"
    ] == 1500


def test_dependency_deduplication(raw_trace):

    result = TraceAnalyzer.analyze(raw_trace)

    # Two server spans must produce only one edge.
    assert result["dependencies"] == [
        {
            "source": "order-service",
            "target": "payment-service",
        }
    ]


def test_missing_parent(raw_trace):

    # Simulate an incomplete distributed trace.
    raw_trace["spans"] = raw_trace["spans"][1:]

    result = TraceAnalyzer.analyze(raw_trace)

    # Missing parent spans must not create
    # fabricated dependency relationships.
    assert result["dependencies"] == []


def test_duplicate_span_id(raw_trace):

    raw_trace["spans"].append(
        raw_trace["spans"][0].copy()
    )

    with pytest.raises(IntegrationError):
        TraceAnalyzer.analyze(raw_trace)


def test_unknown_process(raw_trace):

    raw_trace["spans"][0]["processID"] = "unknown"

    with pytest.raises(IntegrationError):
        TraceAnalyzer.analyze(raw_trace)


def test_negative_duration(raw_trace):

    raw_trace["spans"][0]["duration"] = -1

    with pytest.raises(IntegrationError):
        TraceAnalyzer.analyze(raw_trace)


def test_exception_extraction(raw_trace):

    raw_trace["spans"][1]["logs"] = [
        {
            "timestamp": 1_100_000,
            "fields": [
                {
                    "key": "event",
                    "value": "exception",
                },
                {
                    "key": "exception.type",
                    "value": "RuntimeError",
                },
                {
                    "key": "exception.message",
                    "value": "Simulated failure",
                },
            ],
        }
    ]

    result = TraceAnalyzer.analyze(raw_trace)

    span = next(
        span for span in result["spans"]
        if span["span_id"] == "b" * 16
    )

    assert len(span["exceptions"]) == 1

    assert span["exceptions"][0]["message"] == (
        "Simulated failure"
    )


@pytest.mark.parametrize(
    "threshold",
    [0, -100, float("nan"), float("inf")],
)
def test_invalid_slow_threshold(
    raw_trace,
    threshold,
):

    with pytest.raises(ValueError):
        TraceAnalyzer.analyze(
            raw_trace,
            slow_threshold_ms=threshold,
        )


def test_json_serialization(raw_trace):

    result = TraceAnalyzer.analyze(raw_trace)

    # Reject NaN and Infinity because they are
    # not valid standard JSON numeric values.
    encoded = json.dumps(
        result,
        allow_nan=False,
    )

    assert json.loads(encoded) == result
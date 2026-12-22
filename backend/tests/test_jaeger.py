from datetime import datetime, timedelta, timezone
from unittest.mock import Mock

import pytest

from app.integrations.http_client import (
    HTTPClient,
    IntegrationError,
)
from app.integrations.jaeger import JaegerClient


@pytest.fixture
def http():
    """
    Create a mock HTTP client for each test.

    spec restricts the mock to attributes available
    on our actual HTTPClient class.
    """
    return Mock(spec=HTTPClient)


@pytest.fixture
def client(http):
    # Inject the mock instead of a real HTTP client.
    return JaegerClient(http)


def test_get_services(client, http):

    # Simulate a successful Jaeger response.
    http.get_json.return_value = {
        "data": ["order-service", "payment-service"],
        "errors": None,
    }

    result = client.get_services()

    assert result == [
        "order-service",
        "payment-service",
    ]

    # Verify the correct endpoint was requested.
    http.get_json.assert_called_once_with(
        "/api/services"
    )


def test_get_operations(client, http):

    http.get_json.return_value = {
        "data": ["POST /payments"],
        "errors": None,
    }

    assert client.get_operations(
        "payment-service"
    ) == ["POST /payments"]

    http.get_json.assert_called_once_with(
        "/api/services/payment-service/operations"
    )


def test_search_traces(client, http):

    end = datetime(
        2026, 12, 22, 9, 10,
        tzinfo=timezone.utc,
    )

    start = end - timedelta(minutes=15)

    http.get_json.return_value = {
        "data": [{"traceID": "a" * 32}],
        "errors": None,
    }

    result = client.search_traces(
        service="payment-service",
        start=start,
        end=end,
        operation="POST /payments",
        limit=20,
    )

    assert len(result) == 1

    # Inspect the actual arguments sent to HTTPClient.
    args, kwargs = http.get_json.call_args

    assert args[0] == "/api/traces"

    params = kwargs["params"]

    assert params["service"] == "payment-service"
    assert params["operation"] == "POST /payments"
    assert params["limit"] == 20

    # Verify microsecond timestamp conversion.
    assert int(params["end"]) - int(
        params["start"]
    ) == 900_000_000


def test_empty_trace_search(client, http):

    http.get_json.return_value = {
        "data": [],
        "errors": None,
    }

    end = datetime.now(timezone.utc)

    result = client.search_traces(
        service="payment-service",
        start=end - timedelta(minutes=15),
        end=end,
    )

    # No matching traces is a valid result.
    assert result == []


def test_get_trace(client, http):

    trace_id = "a" * 32

    http.get_json.return_value = {
        "data": [{"traceID": trace_id}],
        "errors": None,
    }

    assert client.get_trace(trace_id) == {
        "traceID": trace_id
    }


def test_mismatched_trace_id(client, http):

    http.get_json.return_value = {
        "data": [{"traceID": "b" * 32}],
        "errors": None,
    }

    # Jaeger returned a different trace than requested.
    with pytest.raises(IntegrationError):
        client.get_trace("a" * 32)


@pytest.mark.parametrize(
    "trace_id",
    ["", "invalid", "../../admin", "a" * 31],
)
def test_invalid_trace_id(client, http, trace_id):

    with pytest.raises(ValueError):
        client.get_trace(trace_id)

    # Invalid input must not trigger a network call.
    http.get_json.assert_not_called()


@pytest.mark.parametrize(
    "response",
    [
        {},
        {"data": None},
        {"data": "invalid"},
        {"data": [123]},
        {
            "data": [],
            "errors": [{"msg": "Storage unavailable"}],
        },
    ],
)
def test_invalid_service_response(
    client,
    http,
    response,
):

    http.get_json.return_value = response

    with pytest.raises(IntegrationError):
        client.get_services()


def test_jaeger_unavailable(client, http):

    # side_effect simulates an exception raised
    # by the underlying HTTP integration.
    http.get_json.side_effect = IntegrationError(
        "Jaeger unavailable"
    )

    with pytest.raises(IntegrationError):
        client.get_services()


def test_timestamp_precision():

    value = datetime(
        1970, 1, 1, 0, 0, 1, 123456,
        tzinfo=timezone.utc,
    )

    assert JaegerClient._to_microseconds(
        value
    ) == "1123456"

import time
import uuid

from fastapi import Request
from fastapi.responses import JSONResponse

from logging_config import logger

# Import the Prometheus metrics defined in metrics.py.
from metrics import (
    REQUEST_COUNT,
    REQUEST_DURATION,
    ACTIVE_REQUESTS
)


async def request_logging_middleware(
    request: Request,
    call_next
):
    # Exclude Prometheus scraping requests from our custom
    # HTTP metrics and logs to avoid monitoring noise.
    if request.url.path == "/metrics":
        return await call_next(request)

    # Generate a unique identifier for the current request.
    request_id = str(uuid.uuid4())

    # Store request-specific data safely.
    request.state.request_id = request_id

    # Start a monotonic timer for latency measurement.
    start_time = time.perf_counter()

    # Increase the number of active requests by one.
    ACTIVE_REQUESTS.inc()

    try:
        try:
            # Pass the request to the downstream application.
            response = await call_next(request)

        except Exception:
            # Record unexpected exceptions with a traceback.
            logger.exception(
                "Unhandled request exception",
                extra={
                    "request_id": request_id,
                    "method": request.method,
                    "path": request.url.path
                }
            )

            # Do not expose internal exception details.
            response = JSONResponse(
                status_code=500,
                content={
                    "detail": "Internal server error",
                    "request_id": request_id
                }
            )

        # Calculate elapsed time in seconds.
        duration_seconds = time.perf_counter() - start_time

        # Convert seconds into milliseconds for readable logs.
        duration_ms = round(duration_seconds * 1000, 2)

        # Obtain the registered route template.
        # Example: /orders/{order_id} instead of /orders/123.
        #
        # This prevents unbounded metric cardinality.
        route = request.scope.get("route")
        endpoint = getattr(route, "path", "unmatched")

        # Increment the counter for this label combination.
        REQUEST_COUNT.labels(
            method=request.method,
            endpoint=endpoint,
            status_code=str(response.status_code)
        ).inc()

        # Record the request latency in the histogram.
        REQUEST_DURATION.labels(
            method=request.method,
            endpoint=endpoint
        ).observe(duration_seconds)

        # Return the request ID to the client.
        response.headers["X-Request-ID"] = request_id

        # Prepare structured logging metadata.
        log_data = {
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms
        }

        # Select the appropriate logging severity.
        if response.status_code >= 500:
            logger.error("Request failed", extra=log_data)

        elif response.status_code >= 400:
            logger.warning("Client error", extra=log_data)

        else:
            logger.info("Request completed", extra=log_data)

        return response

    finally:
        # Always decrease the active request count,
        # even if an exception or cancellation occurs.
        ACTIVE_REQUESTS.dec()

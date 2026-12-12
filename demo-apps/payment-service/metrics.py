
# Import the three Prometheus metric types we need.
from prometheus_client import Counter, Gauge, Histogram


# Counter: Tracks the total number of HTTP requests.
# Counters increase over time and reset on process restart.
#
# Labels allow us to group requests by HTTP method,
# API endpoint and response status code.
REQUEST_COUNT = Counter(
    "http_requests_total",
    "Total number of HTTP requests",
    ["method", "endpoint", "status_code"]
)


# Histogram: Records the distribution of request latency.
# Prometheus uses seconds as the standard time unit.
#
# Buckets represent latency thresholds.
# For example, 0.1 means 100 milliseconds.
REQUEST_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request processing duration in seconds",
    ["method", "endpoint"],
    buckets=(
        0.005,
        0.01,
        0.025,
        0.05,
        0.1,
        0.25,
        0.5,
        1,
        2.5,
        5,
        10
    )
)


# Gauge: Tracks the number of requests currently
# being processed by the application.
#
# Increases when a request enters the middleware.
# Decreases when request processing finishes.
ACTIVE_REQUESTS = Gauge(
    "http_active_requests",
    "Number of HTTP requests currently being processed"
)

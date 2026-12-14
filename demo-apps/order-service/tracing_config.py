
import os

from fastapi import Request

# OpenTelemetry's public tracing API.
from opentelemetry import trace

# Read tracing context from incoming HTTP headers.
from opentelemetry.propagate import extract

# Describe the application that generates telemetry.
from opentelemetry.sdk.resources import Resource

# Actual implementation of the tracing provider.
from opentelemetry.sdk.trace import TracerProvider

# Collect completed spans and export them in batches.
from opentelemetry.sdk.trace.export import BatchSpanProcessor

# Respect the parent sampling decision.
from opentelemetry.sdk.trace.sampling import ParentBased, ALWAYS_ON

# Send spans to Jaeger using OTLP over HTTP.
from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
    OTLPSpanExporter
)

# Identify span types and operation outcomes.
from opentelemetry.trace import SpanKind, Status, StatusCode


def setup_tracing(service_name: str):
    """
    Initialize OpenTelemetry for one application process.

    Each microservice calls this function once during startup.
    """
    # Allow Kubernetes development without a trace backend.
    # Skip explicit SDK initialization when tracing is disabled.
    
    
    if os.getenv("OTEL_SDK_DISABLED", "false").lower() == "true":
        return trace.get_tracer(service_name)
    # Identify the application producing these spans.
    resource = Resource.create({
        "service.name": service_name,
        "service.version": "0.1.0",
        "deployment.environment.name": "local"
    })

    # Configure the SDK that manages span creation.
    provider = TracerProvider(
        resource=resource,

        # Sample all locally initiated traces for learning.
        # Respect the sampling decision of incoming traces.
        sampler=ParentBased(ALWAYS_ON)
    )

    # Read the trace destination from an environment variable.
    # The default points to Jaeger through Docker networking.
    endpoint = os.getenv(
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "http://jaeger:4318/v1/traces"
    )

    # Create an exporter responsible for delivering spans.
    exporter = OTLPSpanExporter(
        endpoint=endpoint,

        # Avoid waiting indefinitely during export failures.
        timeout=5
    )

    # Export spans through a background batching mechanism.
    processor = BatchSpanProcessor(exporter)

    # Connect the processor to the tracing provider.
    provider.add_span_processor(processor)

    # Register the provider globally for this process.
    trace.set_tracer_provider(provider)

    # Return a tracer that can create custom spans.
    return provider.get_tracer(service_name)


async def tracing_middleware(request: Request, call_next):
    """
    Create an incoming HTTP server span.

    This explicit middleware helps us understand context
    propagation rather than hiding everything behind
    automatic framework instrumentation.
    """

    # Do not create traces for monitoring requests.
    # Prometheus scrapes every five seconds, so tracing
    # those requests would create unnecessary noise.
    if request.url.path in {"/metrics", "/health"}:
        return await call_next(request)

    # Extract the parent's tracing information from
    # incoming HTTP headers, if one is present.
    parent_context = extract(dict(request.headers))

    # Retrieve a tracer from our configured provider.
    tracer = trace.get_tracer("aegis.http")

    # Start a SERVER span because this application
    # is receiving an incoming HTTP request.
    with tracer.start_as_current_span(
        request.method,
        context=parent_context,
        kind=SpanKind.SERVER
    ) as span:

        # Record the HTTP request method.
        span.set_attribute(
            "http.request.method",
            request.method
        )

        try:

            # Execute the remaining middleware and route.
            response = await call_next(request)

            # Obtain the registered route template.
            # Avoid using arbitrary URLs as span names.
            route = request.scope.get("route")
            endpoint = getattr(route, "path", "unmatched")

            span.update_name(
                f"{request.method} {endpoint}"
            )

            span.set_attribute("http.route", endpoint)

            # Record the HTTP response status.
            span.set_attribute(
                "http.response.status_code",
                response.status_code
            )

            # Mark server-side failures as span errors.
            if response.status_code >= 500:
                span.set_status(Status(StatusCode.ERROR))

            # Add the trace ID to the HTTP response.
            # This makes manual investigation easier.
            context = span.get_span_context()

            if context.is_valid:
                response.headers["X-Trace-ID"] = (
                    format(context.trace_id, "032x")
                )

            return response

        except Exception:

            # Mark unexpected exceptions as errors.
            # The context manager also records exceptions
            # that escape the span.
            span.set_status(Status(StatusCode.ERROR))

            raise

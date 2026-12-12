
from datetime import datetime, timezone

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, Field

# Used to return appropriate HTTP errors.
from fastapi import HTTPException
# Access the current distributed trace.
from opentelemetry import trace

# Import our tracing initialization and middleware.
from tracing_config import setup_tracing, tracing_middleware

# Import the downstream Payment Service client.
from payment_client import process_payment

# Import functions for exposing Prometheus metrics.
from prometheus_client import (
    generate_latest,
    CONTENT_TYPE_LATEST
)

from middleware import request_logging_middleware
from fault_simulator import fault_simulator


# Create the FastAPI application instance.
app = FastAPI(
    title="AegisSRE Order Service",
    description="Simulated production microservice",
    version="0.1.0"
)


# Initialize the tracing SDK for Order Service.
tracer = setup_tracing("order-service")

# Register our existing logging and metrics middleware.
app.middleware("http")(request_logging_middleware)

# Register tracing LAST so it wraps the existing middleware.
# This keeps the server span active while our logger
# records request information.
app.middleware("http")(tracing_middleware)


# Pydantic model for validating latency configuration.
class LatencyConfig(BaseModel):

    # Accept delays between 0 and 10 seconds.
    # Reject invalid values automatically.
    seconds: float = Field(ge=0, le=10)
class CheckoutRequest(BaseModel):
    """
    Validate the information required for a checkout.
    """

    # Require a positive order identifier.
    order_id: int = Field(gt=0)

    # Require a positive simulated payment amount.
    amount: float = Field(gt=0, le=1000000)

# Basic endpoint providing service information.
@app.get("/")
async def root():
    return {
        "service": "order-service",
        "version": "0.1.0"
    }


# Basic liveness-style health check.
# The process can be alive even if business requests fail.
@app.get("/health")
async def health_check():
    return {
        "status": "healthy",
        "service": "order-service",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat()
    }


# Simulated business endpoint.
@app.get("/orders")
async def get_orders(request: Request):

    # Apply configured faults before returning orders.
    # This may introduce latency or raise an HTTP 500.
    await fault_simulator.apply_fault()

    return {
        "request_id": request.state.request_id,
        "orders": [
            {
                "id": 1,
                "product": "Laptop",
                "status": "completed"
            },
            {
                "id": 2,
                "product": "Monitor",
                "status": "pending"
            }
        ]
    }


# Expose metrics in the Prometheus exposition format.
@app.get("/metrics", include_in_schema=False)
async def metrics():

    # generate_latest() collects registered metrics
    # and serializes them into Prometheus-compatible bytes.
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )


# Enable simulated HTTP 500 errors.
@app.post("/simulate/failure")
async def simulate_failure():

    fault_simulator.enable_failure()

    return {
        "message": "Failure simulation enabled",
        **fault_simulator.get_status()
    }


# Introduce artificial request latency.
@app.post("/simulate/latency")
async def simulate_latency(config: LatencyConfig):

    fault_simulator.set_latency(config.seconds)

    return {
        "message": "Latency simulation enabled",
        **fault_simulator.get_status()
    }


# Disable all simulated failures and delays.
@app.post("/simulate/reset")
async def reset_simulation():

    fault_simulator.reset()

    return {
        "message": "Application restored",
        **fault_simulator.get_status()
    }


# Retrieve the current simulation configuration.
@app.get("/simulate/status")
async def simulation_status():
    return fault_simulator.get_status()



@app.post("/checkout")
async def checkout(
    data: CheckoutRequest,
    request: Request
):
    """
    Simulate a checkout involving two microservices.
    """

    # Apply any Order Service faults configured earlier.
    await fault_simulator.apply_fault()

    # Create a manual child span for order validation.
    with tracer.start_as_current_span(
        "validate_order"
    ) as span:

        # Attach the order ID to this span.
        # Unlike Prometheus labels, span attributes can
        # contain identifiers useful for investigation.
        span.set_attribute("order.id", data.order_id)

        # Our demo supports the two existing example orders.
        if data.order_id not in {1, 2}:
            raise HTTPException(
                status_code=404,
                detail="Order not found"
            )

    # Create a custom span around payment-related logic.
    # The automatic HTTPX CLIENT span will be its child.
    with tracer.start_as_current_span(
        "checkout_payment"
    ) as span:

        span.set_attribute("order.id", data.order_id)

        # Send a request to the downstream microservice.
        payment = await process_payment(
            order_id=data.order_id,
            amount=data.amount
        )

    # Obtain the current server span's tracing context.
    context = trace.get_current_span().get_span_context()

    # Convert the trace ID into a readable string.
    trace_id = (
        format(context.trace_id, "032x")
        if context.is_valid
        else None
    )

    # Return the result to the original client.
    return {
        "message": "Checkout completed",
        "order_id": data.order_id,
        "payment": payment,
        "request_id": request.state.request_id,
        "trace_id": trace_id
    }


import asyncio
import uuid

from datetime import datetime, timezone

from fastapi import FastAPI, Request, Response
from pydantic import BaseModel, Field

# Prometheus metric exposition utilities.
from prometheus_client import (
    generate_latest,
    CONTENT_TYPE_LATEST
)

# Reuse our existing observability middleware.
from middleware import request_logging_middleware

# Reuse the fault simulation component.
from fault_simulator import fault_simulator

# Initialize distributed tracing.
from tracing_config import setup_tracing, tracing_middleware

# Structured application logger.
from logging_config import logger


# Create an independent FastAPI application.
app = FastAPI(
    title="AegisSRE Payment Service",
    description="Simulated downstream payment microservice",
    version="0.1.0"
)


# Configure OpenTelemetry using this service's identity.
tracer = setup_tracing("payment-service")


# Register logging and metrics middleware.
app.middleware("http")(request_logging_middleware)

# Register tracing as the outer middleware.
app.middleware("http")(tracing_middleware)


class PaymentRequest(BaseModel):
    """
    Validate incoming simulated payment information.
    """

    order_id: int = Field(gt=0)

    amount: float = Field(gt=0, le=1000000)


class LatencyConfig(BaseModel):
    """
    Validate the artificial latency configuration.
    """

    seconds: float = Field(ge=0, le=10)


@app.get("/")
async def root():

    # Return basic service information.
    return {
        "service": "payment-service",
        "version": "0.1.0"
    }


@app.get("/health")
async def health_check():

    # Basic process-level liveness check.
    return {
        "status": "healthy",
        "service": "payment-service",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat()
    }


@app.post("/payments")
async def create_payment(
    data: PaymentRequest,
    request: Request
):
    """
    Simulate processing a payment.

    No real financial transaction is performed.
    """

    # Create a manual business-operation span.
    with tracer.start_as_current_span(
        "process_payment"
    ) as span:

        # Attach relevant business context to the span.
        span.set_attribute("order.id", data.order_id)

        # Explicitly identify the operation as simulated.
        span.set_attribute("payment.simulated", True)

        # Apply configured failures or artificial delays.
        #
        # When this component becomes slow, the span
        # will show exactly where the time was spent.
        await fault_simulator.apply_fault()

        # Simulate 100 milliseconds of normal processing.
        # asyncio.sleep does not block the event-loop thread.
        await asyncio.sleep(0.1)

        # Generate a unique simulated payment identifier.
        payment_id = str(uuid.uuid4())

        # Record successful business activity.
        logger.info(
            "Simulated payment completed",
            extra={
                "request_id": request.state.request_id
            }
        )

        # Return the simulated payment result.
        return {
            "payment_id": payment_id,
            "order_id": data.order_id,
            "amount": data.amount,
            "status": "completed",
            "simulated": True
        }


@app.get("/metrics", include_in_schema=False)
async def metrics():

    # Expose metrics for Prometheus scraping.
    return Response(
        content=generate_latest(),
        media_type=CONTENT_TYPE_LATEST
    )


@app.post("/simulate/failure")
async def simulate_failure():

    # Enable controlled HTTP 500 errors.
    fault_simulator.enable_failure()

    return fault_simulator.get_status()


@app.post("/simulate/latency")
async def simulate_latency(config: LatencyConfig):

    # Introduce controlled payment processing latency.
    fault_simulator.set_latency(config.seconds)

    return fault_simulator.get_status()


@app.post("/simulate/reset")
async def reset_simulation():

    # Restore normal application behavior.
    fault_simulator.reset()

    return fault_simulator.get_status()


@app.get("/simulate/status")
async def simulation_status():

    # Retrieve the currently configured fault state.
    return fault_simulator.get_status()

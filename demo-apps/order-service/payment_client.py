
import os

import httpx

from fastapi import HTTPException

# Automatically generate CLIENT spans and inject
# tracing headers into outgoing HTTP requests.
from opentelemetry.instrumentation.httpx import (
    HTTPXClientInstrumentor
)


# Instrument HTTPX once during module initialization.
HTTPXClientInstrumentor().instrument()


# Read the Payment Service address from configuration.
PAYMENT_SERVICE_URL = os.getenv(
    "PAYMENT_SERVICE_URL",
    "http://payment-service:8002"
)


async def process_payment(order_id: int, amount: float):
    """
    Send a simulated payment request to Payment Service.

    This is strictly a demonstration. No real money moves.
    """

    # Configure network-operation timeouts.
    timeout = httpx.Timeout(
        5.0,
        connect=2.0
    )

    try:

        # Create an asynchronous HTTP client.
        # The async context manager closes its network
        # resources when the block finishes.
        async with httpx.AsyncClient(
            timeout=timeout
        ) as client:

            # Send the payment information as JSON.
            #
            # HTTPX instrumentation automatically creates
            # a CLIENT span and injects traceparent.
            response = await client.post(
                f"{PAYMENT_SERVICE_URL}/payments",
                json={
                    "order_id": order_id,
                    "amount": amount
                }
            )

            # Raise an exception for unsuccessful
            # HTTP response status codes.
            response.raise_for_status()

            # Convert the JSON response into Python data.
            return response.json()

    except httpx.TimeoutException:

        # A downstream operation exceeded its timeout.
        raise HTTPException(
            status_code=504,
            detail="Payment Service timed out"
        )

    except httpx.HTTPStatusError:

        # Payment Service returned an unsuccessful response.
        # Avoid exposing internal downstream error details.
        raise HTTPException(
            status_code=502,
            detail="Payment Service returned an error"
        )

    except httpx.RequestError:

        # A network-level failure prevented communication.
        raise HTTPException(
            status_code=503,
            detail="Payment Service unavailable"
        )

    except ValueError:

        # The downstream service did not return valid JSON.
        raise HTTPException(
            status_code=502,
            detail="Invalid Payment Service response"
        )

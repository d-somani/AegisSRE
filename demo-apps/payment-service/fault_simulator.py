
import asyncio

from fastapi import HTTPException


class FaultSimulator:
    """
    Manages controlled failures in our local demo service.

    This is intended for testing AegisSRE, not for
    exposing fault controls in a production application.
    """

    def __init__(self):
        # Initially, the application operates normally.
        self.failure_enabled = False

        # Artificial latency is measured in seconds.
        self.latency_seconds = 0.0

    async def apply_fault(self):
        # Capture the current configuration for this request.
        latency = self.latency_seconds
        failure = self.failure_enabled

        # Simulate a slow database or external API.
        # asyncio.sleep does not block the event loop.
        if latency > 0:
            await asyncio.sleep(latency)

        # Simulate an internal application failure.
        # FastAPI converts HTTPException into an HTTP response.
        if failure:
            raise HTTPException(
                status_code=500,
                detail="Simulated internal server failure"
            )

    def enable_failure(self):
        # Future requests will return HTTP 500.
        self.failure_enabled = True

    def set_latency(self, seconds: float):
        # Future requests will experience artificial latency.
        self.latency_seconds = seconds

    def reset(self):
        # Restore the application to its normal state.
        self.failure_enabled = False
        self.latency_seconds = 0.0

    def get_status(self):
        # Return the currently active fault configuration.
        return {
            "failure_enabled": self.failure_enabled,
            "latency_seconds": self.latency_seconds
        }


# Create one shared simulator instance for this process.
# All requests handled by this process use this instance.
fault_simulator = FaultSimulator()

import logging
import time
from typing import Any

import httpx


# Create a module-specific logger.
logger = logging.getLogger(__name__)


class IntegrationError(Exception):
    """
    Represents a failure while communicating
    with an external system.
    """

    pass


class HTTPClient:
    """
    Reusable synchronous HTTP client for
    external observability systems.
    """

    # Retry only selected temporary server errors.
    RETRYABLE_STATUS_CODES = {
        429, 502, 503, 504
    }

    def __init__(
        self,
        base_url: str,
        max_retries: int = 2
    ):

        # Prevent invalid or excessive retry settings.
        if not 0 <= max_retries <= 3:
            raise ValueError(
                "max_retries must be between 0 and 3"
            )

        self.max_retries = max_retries

        # Create a reusable client instead of opening
        # a new connection for every HTTP request.
        self.client = httpx.Client(

            # Common address for this external system.
            base_url=base_url.rstrip("/"),

            # Configure different timeout categories.
            timeout=httpx.Timeout(
                connect=3.0,
                read=10.0,
                write=5.0,
                pool=3.0
            ),

            # Limit simultaneous connections to
            # protect our external dependencies.
            limits=httpx.Limits(
                max_connections=10,
                max_keepalive_connections=5,
                keepalive_expiry=30.0
            ),

            # Do not automatically follow redirects.
            follow_redirects=False,

            # Ignore environment proxy settings.
            # Our integrations use local services.
            trust_env=False
        )

    def get_json(
        self,
        path: str,
        params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        Execute a GET request and return a JSON object.
        Retry selected temporary failures.
        """

        # Accept only relative endpoint paths.
        # The destination comes from base_url.
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError(
                "Expected a relative endpoint path"
            )

        # Two retries means three total attempts:
        # one original request and two retries.
        for attempt in range(self.max_retries + 1):

            try:

                # HTTPX automatically encodes
                # query parameters into the URL.
                response = self.client.get(
                    path,
                    params=params
                )

                # Raise an exception for unsuccessful
                # HTTP response status codes.
                response.raise_for_status()

                # Convert JSON into a Python object.
                data = response.json()

                # Our integrations expect JSON objects,
                # not arrays or primitive values.
                if not isinstance(data, dict):
                    raise IntegrationError(
                        "Expected a JSON object"
                    )

                return data

            except httpx.HTTPStatusError as exc:

                status = exc.response.status_code

                # Permanent errors should not be retried.
                if status not in self.RETRYABLE_STATUS_CODES:
                    raise IntegrationError(
                        f"External service returned HTTP {status}"
                    ) from exc

                # Stop when the retry budget is exhausted.
                if attempt == self.max_retries:
                    raise IntegrationError(
                        f"External service unavailable: HTTP {status}"
                    ) from exc

            except (
                httpx.ConnectError,
                httpx.TimeoutException
            ) as exc:

                # Retry temporary connectivity failures.
                if attempt == self.max_retries:
                    raise IntegrationError(
                        "External service connection failed"
                    ) from exc

            except httpx.RequestError as exc:

                # Handle other HTTP transport failures.
                raise IntegrationError(
                    "External HTTP request failed"
                ) from exc

            except ValueError as exc:

                # Invalid JSON should not be treated
                # as valid investigation evidence.
                raise IntegrationError(
                    "External service returned invalid JSON"
                ) from exc

            # Exponential backoff:
            # 0.5 seconds, 1 second, 2 seconds...
            delay = 0.5 * (2 ** attempt)

            logger.warning(
                "External request failed; retrying in %.1fs",
                delay
            )

            time.sleep(delay)

        # Defensive fallback.
        raise IntegrationError(
            "External request failed"
        )

    def close(self) -> None:
        """
        Release pooled network connections.
        """

        self.client.close()

    def __enter__(self):
        # Allow usage with Python's 'with' statement.
        return self

    def __exit__(self, exc_type, exc_value, traceback):

        # Release resources even when an exception occurs.
        self.close()
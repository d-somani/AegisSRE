import os
from collections.abc import Iterator
from contextlib import contextmanager

import pika
from pika.adapters.blocking_connection import BlockingChannel


class RabbitMQClient:
    """Manage RabbitMQ connections and channels for business services."""

    def __init__(self) -> None:
        # Read authentication details from the environment.
        credentials = pika.PlainCredentials(
            username=os.environ["RABBITMQ_USER"],
            password=os.environ["RABBITMQ_PASSWORD"],
        )

        # Store configuration now and connect when a channel is requested.
        self._parameters = pika.ConnectionParameters(
            host=os.getenv("RABBITMQ_HOST", "rabbitmq"),
            port=int(os.getenv("RABBITMQ_PORT", "5672")),
            virtual_host=os.getenv("RABBITMQ_VHOST", "/aegis"),
            credentials=credentials,
            heartbeat=60,
            blocked_connection_timeout=30,
            socket_timeout=5,
            stack_timeout=15,
            connection_attempts=3,
            retry_delay=2,
        )

    @contextmanager
    def channel(self) -> Iterator[BlockingChannel]:
        """Open a connection and channel for one unit of work and close both on exit."""
        connection = pika.BlockingConnection(self._parameters)
        channel = None
        try:
            channel = connection.channel()
            yield channel
        finally:
            try:
                if channel is not None and channel.is_open:
                    channel.close()
            finally:
                # Release the connection even if channel creation or cleanup fails.
                if connection.is_open:
                    connection.close()

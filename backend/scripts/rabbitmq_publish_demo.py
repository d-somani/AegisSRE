import json
from datetime import datetime, timezone
from uuid import uuid4

import pika

from app.integrations.rabbitmq import RabbitMQClient


# Use an isolated queue for learning and testing.
# Do not publish fake jobs into the real job queue.
DEMO_QUEUE = "aegis.demo.messages"


def main():

    # Create our RabbitMQ integration client.
    client = RabbitMQClient()

    # Generate a unique identifier for this message.
    message_id = str(uuid4())

    # Create a Python dictionary representing our event.
    message = {
        "message_id": message_id,
        "event_type": "demo.message",
        "created_at": datetime.now(
            timezone.utc
        ).isoformat(),
        "payload": {
            "message": "Hello from AegisSRE"
        },
    }

    # Serialize the dictionary into JSON.
    # Encode the JSON string into bytes for transmission.
    body = json.dumps(message).encode("utf-8")

    with client.channel() as channel:

        # Create a durable test queue.
        channel.queue_declare(
            queue=DEMO_QUEUE,
            durable=True,
            arguments={"x-queue-type": "classic"},
        )

        # Enable publisher confirmations.
        # Pika waits for broker confirmation when publishing.
        channel.confirm_delivery()

        # Publish using RabbitMQ's default exchange.
        channel.basic_publish(

            # Empty string represents the default exchange.
            exchange="",

            # Default exchange routes by exact queue name.
            routing_key=DEMO_QUEUE,

            # Actual serialized message.
            body=body,

            # Require the message to be routable.
            mandatory=True,

            properties=pika.BasicProperties(

                # Describe the format of the message body.
                content_type="application/json",
                content_encoding="utf-8",

                # Request persistent message storage.
                delivery_mode=2,

                # AMQP-level message identifier.
                message_id=message_id,

                # AMQP-level event type.
                type="demo.message",
            ),
        )

        print("Message confirmed by RabbitMQ")
        print("Message ID:", message_id)
        print("Queue:", DEMO_QUEUE)


if __name__ == "__main__":
    main()
import json

from app.integrations.rabbitmq import RabbitMQClient


DEMO_QUEUE = "aegis.demo.messages"


def main():

    client = RabbitMQClient()

    with client.channel() as channel:

        # Verify that the test queue already exists.
        channel.queue_declare(
            queue=DEMO_QUEUE,
            passive=True,
        )

        # Retrieve one message from the queue.
        # auto_ack=False means we must explicitly
        # acknowledge successful processing.
        method, properties, body = channel.basic_get(
            queue=DEMO_QUEUE,
            auto_ack=False,
        )

        # RabbitMQ returns None when no message
        # is currently available.
        if method is None:
            print("Queue is empty")
            return

        print("Delivery tag:", method.delivery_tag)
        print("Redelivered:", method.redelivered)

        try:

            # Deserialize bytes into a Python dictionary.
            message = json.loads(body.decode("utf-8"))

            # Validate the expected demo message structure.
            if not isinstance(message, dict):
                raise ValueError("Expected a JSON object")

            if message.get("event_type") != "demo.message":
                raise ValueError("Unexpected event type")

            print("Message received:", message)

        except (UnicodeDecodeError, ValueError):

            # Invalid messages should not be retried
            # indefinitely because retrying will not fix them.
            # Our demo queue has no dead-letter exchange.
            channel.basic_reject(
                delivery_tag=method.delivery_tag,
                requeue=False,
            )

            print("Invalid message rejected")
            return

        # Acknowledge only after processing succeeds.
        channel.basic_ack(
            delivery_tag=method.delivery_tag,
        )

        print("Message acknowledged successfully")


if __name__ == "__main__":
    main()
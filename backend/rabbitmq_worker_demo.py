import json
import os
import time

from app.integrations.rabbitmq import RabbitMQClient


# Keep experimental messages separate from real jobs.
DEMO_QUEUE = "aegis.demo.messages"

# Simulate an investigation that takes time.
PROCESSING_SECONDS = 5


def process_message(channel, method, properties, body):
    """
    Callback invoked by Pika for each incoming message.
    """

    # Identify which worker process received the message.
    worker_id = os.getpid()

    print(
        f"Worker {worker_id} received "
        f"message {properties.message_id}",
        flush=True,
    )

    print(
        f"Redelivered: {method.redelivered}",
        flush=True,
    )

    try:
        # Convert incoming bytes into a Python object.
        message = json.loads(body.decode("utf-8"))

        # Validate the demo message.
        if not isinstance(message, dict):
            raise ValueError("Expected JSON object")

        if message.get("event_type") != "demo.message":
            raise ValueError("Unexpected event type")

    except (UnicodeDecodeError, ValueError):

        # Retrying malformed messages will not fix them.
        # This demo queue has no dead-letter exchange.
        channel.basic_reject(
            delivery_tag=method.delivery_tag,
            requeue=False,
        )

        print("Invalid message rejected", flush=True)
        return

    print("Processing started", flush=True)

    # Simulate a short investigation.
    # Blocking sleep is acceptable for this short demo,
    # but not for our future long-running worker.
    time.sleep(PROCESSING_SECONDS)

    # Acknowledge only after processing succeeds.
    channel.basic_ack(
        delivery_tag=method.delivery_tag,
    )

    print("Processing completed. ACK sent.", flush=True)


def main():

    client = RabbitMQClient()

    with client.channel() as channel:

        # Ensure the demo queue exists.
        channel.queue_declare(
            queue=DEMO_QUEUE,
            durable=True,
            arguments={"x-queue-type": "classic"},
        )

        # Allow only one outstanding unacknowledged
        # delivery per consumer.
        channel.basic_qos(prefetch_count=1)

        # Register our callback.
        channel.basic_consume(
            queue=DEMO_QUEUE,
            on_message_callback=process_message,
            auto_ack=False,
        )

        print(f"Worker PID: {os.getpid()}", flush=True)
        print("Waiting for messages...", flush=True)

        try:
            # Continuously receive messages.
            channel.start_consuming()

        except KeyboardInterrupt:

            # Gracefully stop when Ctrl+C is pressed.
            print("Stopping worker...", flush=True)

            if channel.is_open:
                channel.stop_consuming()


if __name__ == "__main__":
    main()

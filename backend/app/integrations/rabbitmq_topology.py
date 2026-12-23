from pika.adapters.blocking_connection import BlockingChannel


# Centralize names so publishers and consumers
# always use the same RabbitMQ topology.
EXCHANGE_NAME = "aegis.events"

INVESTIGATION_QUEUE = "aegis.investigation.jobs"

INVESTIGATION_ROUTING_KEY = "investigation.requested"


def declare_topology(channel: BlockingChannel) -> None:
    """
    Declare the exchange, queue and binding required
    by AegisSRE investigation jobs.
    """

    # Create a direct exchange.
    # Direct exchanges use exact routing-key matching.
    channel.exchange_declare(
        exchange=EXCHANGE_NAME,
        exchange_type="direct",

        # Preserve the exchange across broker restarts.
        durable=True,

        # Do not automatically delete the exchange
        # when its bindings disappear.
        auto_delete=False,
    )

    # Create the investigation job queue.
    channel.queue_declare(
        queue=INVESTIGATION_QUEUE,

        # Preserve the queue across broker restarts.
        durable=True,

        # Allow multiple connections to access the queue.
        exclusive=False,

        # Preserve the queue when consumers disconnect.
        auto_delete=False,

        # Explicitly choose a classic queue for our
        # lightweight single-node local environment.
        arguments={
            "x-queue-type": "classic",
        },
    )

    # Bind the queue to the exchange using an exact
    # routing key.
    channel.queue_bind(
        exchange=EXCHANGE_NAME,
        queue=INVESTIGATION_QUEUE,
        routing_key=INVESTIGATION_ROUTING_KEY,
    )

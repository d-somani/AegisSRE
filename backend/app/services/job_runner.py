"""Run as python -m app.services.job_runner publisher|worker."""
import argparse
import json
import logging
import socket
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import UUID

import pika
from sqlalchemy.exc import SQLAlchemyError

from app.core.dependencies import investigation_context
from app.integrations.http_client import IntegrationError
from app.integrations.rabbitmq import RabbitMQClient
from app.integrations.rabbitmq_topology import EXCHANGE_NAME, INVESTIGATION_QUEUE, declare_topology
from app.repositories import investigation_jobs as jobs
from app.services.investigation_service import IncidentNotFoundError, UnsupportedTargetError

log = logging.getLogger(__name__)


def publish(channel, event):
    channel.basic_publish(
        exchange=EXCHANGE_NAME, routing_key=event.routing_key, mandatory=True,
        body=json.dumps(event.payload).encode(),
        properties=pika.BasicProperties(delivery_mode=2, message_id=str(event.id),
                                        type=event.event_type, content_type="application/json"),
    )


def publisher(channel):
    channel.confirm_delivery()
    while True:
        event = jobs.claim_event()
        if event is None:
            channel.connection.sleep(1)
            continue
        try:
            publish(channel, event)
        except pika.exceptions.AMQPError:
            jobs.finish_event(event, False)
            log.warning("Publication deferred for event %s, attempt %d", event.id, event.publish_attempts)
            raise
        jobs.finish_event(event, True)


def process(claim):
    try:
        with investigation_context() as investigation:
            bundle = investigation.collect(claim.incident_id, claim.window_minutes, claim.evaluation_time)
    except (IncidentNotFoundError, UnsupportedTargetError, ValueError):
        jobs.finish_job(claim, permanent=True)
    except IntegrationError:
        jobs.finish_job(claim)
    else:
        jobs.finish_job(claim, bundle)


def message_job_id(body):
    data = json.loads(body)
    if not isinstance(data, dict) or set(data) != {"job_id"} or not isinstance(data["job_id"], str):
        raise ValueError("Invalid job message")
    return UUID(data["job_id"])


def worker(channel):
    channel.basic_qos(prefetch_count=1)
    sweep_at = 0
    with ThreadPoolExecutor(max_workers=1) as pool:
        for method, _, body in channel.consume(INVESTIGATION_QUEUE, inactivity_timeout=1):
            if time.monotonic() >= sweep_at:
                jobs.recover()
                sweep_at = time.monotonic() + 5
            if method is None:
                continue
            try:
                job_id = message_job_id(body)
            except (ValueError, UnicodeError):
                log.warning("Rejecting malformed investigation message")
                channel.basic_reject(method.delivery_tag, requeue=False)
                continue
            claim = jobs.claim_job(job_id, socket.gethostname())
            if claim:
                future = pool.submit(process, claim)
                renew_at = time.monotonic() + 20
                while not future.done():
                    # Only this thread touches Pika; sleep services socket I/O and heartbeats.
                    channel.connection.sleep(0.25)
                    if time.monotonic() >= renew_at:
                        jobs.renew(claim)
                        renew_at = time.monotonic() + 20
                future.result()
            channel.basic_ack(method.delivery_tag)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("role", choices=["publisher", "worker"])
    role = parser.parse_args().role
    while True:
        try:
            with RabbitMQClient().channel() as channel:
                declare_topology(channel)
                (publisher if role == "publisher" else worker)(channel)
        except (SQLAlchemyError, pika.exceptions.AMQPError, OSError) as exc:
            log.warning("%s reconnect after %s", role, type(exc).__name__)
            time.sleep(5)


if __name__ == "__main__":
    main()

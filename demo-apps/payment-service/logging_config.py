
import json
import logging
import os
import sys

from datetime import datetime, timezone
from pathlib import Path
# Access the currently active OpenTelemetry span.
from opentelemetry import trace

# This handler automatically rotates large log files.
from logging.handlers import RotatingFileHandler


class JSONFormatter(logging.Formatter):
    """
    Converts Python LogRecord objects into structured JSON.
    Each log entry will occupy one line.
    """

    def format(self, record):

        # Build the common fields present in every log.
        log_data = {
            "timestamp": datetime.fromtimestamp(
                record.created,
                timezone.utc
            ).isoformat(),

            "level": record.levelname,
            "service": "payment-service",
            "message": record.getMessage()
        }

        # These fields may be supplied by our middleware
        # through the logging library's extra parameter.
        optional_fields = (
            "request_id",
            "method",
            "path",
            "status_code",
            "duration_ms"
        )

        # Only include fields available on this LogRecord.
        for field in optional_fields:
            if hasattr(record, field):
                log_data[field] = getattr(record, field)

        # Include a formatted traceback when an exception
        # has been attached to the log record.
        if record.exc_info:
            log_data["exception"] = self.formatException(
                record.exc_info
            )

       
        # Retrieve the span associated with the current
        # execution context.
        current_span = trace.get_current_span()

        # Obtain its trace and span identifiers.
        span_context = current_span.get_span_context()

        # A log may be generated outside an active trace.
        # Only attach identifiers when the context is valid.
        if span_context.is_valid:

            # Convert the 128-bit trace identifier into
            # a 32-character hexadecimal string.
            log_data["trace_id"] = format(
                span_context.trace_id,
                "032x"
            )

            # Convert the 64-bit span identifier into
            # a 16-character hexadecimal string.
            log_data["span_id"] = format(
                span_context.span_id,
                "016x"
            )

        # Serialize the completed structured log.
        return json.dumps(log_data)



def setup_logger():

    # Retrieve the named logger instance.
    logger = logging.getLogger("payment-service")

    # Record INFO, WARNING, ERROR and CRITICAL messages.
    logger.setLevel(logging.INFO)

    # Prevent registering duplicate handlers if the
    # setup function is called again.
    if logger.handlers:
        return logger

    # Create one formatter that both handlers can share.
    formatter = JSONFormatter()

    # HANDLER 1:
    # Write JSON logs to standard output so Docker
    # can continue capturing our application logs.
    console_handler = logging.StreamHandler(sys.stdout)

    console_handler.setFormatter(formatter)

    logger.addHandler(console_handler)

    # Read the log directory from an environment variable.
    # If it is not configured, use a local logs directory.
    log_dir = Path(
        os.getenv("LOG_DIR", "logs")
    )

    # Create the directory and any missing parent
    # directories. Do not fail if it already exists.
    log_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    # HANDLER 2:
    # Write JSON logs to a file and rotate the file
    # when it becomes approximately 5 MiB in size.
    file_handler = RotatingFileHandler(
        filename=log_dir / "payment-service.log",

        maxBytes=5 * 1024 * 1024,

        # Retain up to three rotated backup files.
        backupCount=3,

        encoding="utf-8"
    )

    # Use the same JSON format for the file handler.
    file_handler.setFormatter(formatter)

    # Register the second handler with our logger.
    logger.addHandler(file_handler)

    # Prevent propagation to ancestor loggers,
    # which could otherwise duplicate log output.
    logger.propagate = False

    return logger


# Initialize the shared logger when this module is imported.
logger = setup_logger()

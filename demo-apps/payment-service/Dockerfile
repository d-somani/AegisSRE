
# Use an official Python 3.12 Linux base image.
# The slim variant contains fewer operating system packages,
# which helps reduce the final image size.
FROM python:3.12-slim

# Prevent Python from generating .pyc bytecode files.
ENV PYTHONDONTWRITEBYTECODE=1

# Disable Python output buffering so logs are immediately
# available through Docker's logging system.
ENV PYTHONUNBUFFERED=1

# Set the working directory inside the container.
# Subsequent commands execute relative to this directory.
WORKDIR /app

# Copy dependency definitions before application code.
# This allows Docker to reuse the dependency installation
# layer when only our Python source code changes.
COPY requirements.txt .

# Install application dependencies inside the image.
# Avoid retaining pip's download cache to reduce image size.
RUN pip install --no-cache-dir -r requirements.txt

# Create a non-root user for improved container security.
RUN useradd --create-home --uid 10001 appuser

# Copy application files into the container.
# Assign ownership to the non-root application user.
COPY --chown=appuser:appuser . .

# Create the log directory while building the image.
# The application runs as a non-root user, so explicitly
# assign directory ownership to that user.
RUN mkdir -p /app/logs && chown appuser:appuser /app/logs

# Switch to the non-root application user.
USER appuser

# Document the port used by our application.
# EXPOSE does not publish the port to the host.
# Payment Service listens on port 8002.
EXPOSE 8002

# Start the Payment Service FastAPI application.
CMD ["python", "-m", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8002", "--no-access-log"]
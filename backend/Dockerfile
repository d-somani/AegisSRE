# Use a lightweight Python 3.12 Linux base image.
FROM python:3.12-slim

# Prevent generation of Python bytecode files.
ENV PYTHONDONTWRITEBYTECODE=1

# Ensure application logs appear immediately.
ENV PYTHONUNBUFFERED=1

# Set the container working directory.
WORKDIR /app

# Copy dependencies first to leverage Docker caching.
COPY requirements.txt .

# Install application and database dependencies.
RUN pip install --no-cache-dir -r requirements.txt

# Create a dedicated non-root application user.
RUN useradd --create-home --uid 10001 appuser

# Copy the FastAPI application.
COPY --chown=appuser:appuser app ./app

# Copy Alembic migration files.
COPY --chown=appuser:appuser alembic ./alembic

# Copy Alembic configuration.
COPY --chown=appuser:appuser alembic.ini .

# Run the container as an unprivileged user.
USER appuser

# Document the FastAPI application port.
EXPOSE 8000

# Retain a single worker to limit laptop resource usage.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]
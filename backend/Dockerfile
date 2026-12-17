
# Use the same Python version as our demo applications.
FROM python:3.12-slim

# Avoid generating Python bytecode files.
ENV PYTHONDONTWRITEBYTECODE=1

# Immediately flush Python application logs.
ENV PYTHONUNBUFFERED=1

# Set the container working directory.
WORKDIR /app

# Copy dependencies separately for Docker layer caching.
COPY requirements.txt .

# Install only runtime dependencies.
RUN pip install --no-cache-dir -r requirements.txt

# Create a restricted non-root application user.
RUN useradd --create-home --uid 10001 appuser

# Copy application source code.
COPY --chown=appuser:appuser app ./app

# Run the application without root privileges.
USER appuser

# Document the application's listening port.
EXPOSE 8000

# Run one Uvicorn worker.
#
# Multiple workers would maintain separate in-memory
# repositories, resulting in inconsistent incident data.
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1"]

# One image for both the API and the ingest job; docker-compose picks the command.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Install dependencies first so Docker can cache this layer between code changes.
COPY pyproject.toml ./
RUN mkdir mantis && touch mantis/__init__.py && pip install . && rm -rf mantis

COPY mantis ./mantis
RUN pip install --no-deps .

# Run as a non-root user.
RUN useradd --create-home mantis && mkdir -p /data && chown mantis /data
USER mantis

ENV MANTIS_DATA_DIR=/data MANTIS_CONFIG_DIR=/config
EXPOSE 8000
CMD ["uvicorn", "mantis.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

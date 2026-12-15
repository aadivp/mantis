# One image for both the API and the ingest job; docker-compose picks the command.
FROM python:3.12-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /app

# Tesseract: open-source OCR that reads photos and scanned bills.
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

# Install dependencies first so Docker can cache this layer between code changes.
COPY pyproject.toml ./
RUN mkdir mantis && touch mantis/__init__.py && pip install . && rm -rf mantis

COPY mantis ./mantis
RUN pip install --no-deps .

# Bake the embedding model into the image so the first request doesn't download it.
ENV FASTEMBED_CACHE_PATH=/models
RUN python -c "from mantis.rag.embed import FastEmbedder; FastEmbedder()"

# Run as a non-root user.
RUN useradd --create-home mantis && mkdir -p /data && chown mantis /data && chown -R mantis /models
USER mantis

ENV MANTIS_DATA_DIR=/data MANTIS_CONFIG_DIR=/config MANTIS_MIGRATIONS_DIR=/migrations
EXPOSE 8000
CMD ["uvicorn", "mantis.api.main:app", "--host", "0.0.0.0", "--port", "8000"]

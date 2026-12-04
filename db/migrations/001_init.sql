-- Postgres schema for Mantis's operational data.
-- Price rows themselves live in Parquet files (queried with DuckDB), not here.
-- This file runs automatically the first time the Postgres container starts.

CREATE EXTENSION IF NOT EXISTS vector;  -- pgvector, for semantic search in v2 (RAG)

CREATE TABLE IF NOT EXISTS hospitals (
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    metro    TEXT NOT NULL,
    website  TEXT,
    city     TEXT,
    state    TEXT,
    lat      DOUBLE PRECISION,
    lon      DOUBLE PRECISION
);

-- One row per hospital per ingest attempt: an audit trail of every refresh.
CREATE TABLE IF NOT EXISTS ingest_runs (
    id           BIGSERIAL PRIMARY KEY,
    hospital_id  TEXT NOT NULL REFERENCES hospitals(id),
    source_url   TEXT NOT NULL,
    status       TEXT NOT NULL CHECK (status IN ('running', 'ok', 'warning', 'failed')),
    started_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    summary      JSONB,
    error        TEXT
);
CREATE INDEX IF NOT EXISTS ingest_runs_hospital_idx ON ingest_runs (hospital_id, started_at DESC);

CREATE TABLE IF NOT EXISTS quality_issues (
    id          BIGSERIAL PRIMARY KEY,
    run_id      BIGINT NOT NULL REFERENCES ingest_runs(id) ON DELETE CASCADE,
    severity    TEXT NOT NULL CHECK (severity IN ('warning', 'error')),
    check_name  TEXT NOT NULL,
    detail      TEXT NOT NULL
);

-- Searchable catalog of procedures. `search` is a full-text index column that
-- Postgres keeps up to date automatically.
CREATE TABLE IF NOT EXISTS procedures (
    code       TEXT NOT NULL,
    code_type  TEXT NOT NULL,
    name       TEXT NOT NULL,
    category   TEXT NOT NULL,
    search     TSVECTOR GENERATED ALWAYS AS (to_tsvector('english', name || ' ' || category)) STORED,
    embedding  vector(1024),  -- filled in v2 for "knee scan" -> 73721 style semantic search
    PRIMARY KEY (code, code_type)
);
CREATE INDEX IF NOT EXISTS procedures_search_idx ON procedures USING GIN (search);

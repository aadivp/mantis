-- Vector search (RAG) tables. Filled by `mantis-ingest index`.
-- Embeddings are 384-dimensional (BAAI/bge-small-en-v1.5), compared by cosine distance.
-- Safe to re-run: `mantis-ingest migrate` applies every file in this folder in order.

CREATE EXTENSION IF NOT EXISTS vector;

-- The v1 placeholder column is replaced by code_catalog below.
ALTER TABLE procedures DROP COLUMN IF EXISTS embedding;

-- Billing codes with the different ways hospitals describe them on bills
-- ("HC MRI LOEX JT WO IV CONT" and "MRI LOWER EXT JOINT WO CONT" are both CPT 73721).
-- Used to find the code for a bill line that doesn't print one.
CREATE TABLE IF NOT EXISTS code_catalog (
    id           BIGSERIAL PRIMARY KEY,
    code         TEXT NOT NULL,
    code_type    TEXT NOT NULL,
    description  TEXT NOT NULL,
    hospitals    INT  NOT NULL,          -- how many hospitals use this wording
    embedding    vector(384) NOT NULL
);
CREATE INDEX IF NOT EXISTS code_catalog_code_idx ON code_catalog (code, code_type);
CREATE INDEX IF NOT EXISTS code_catalog_embedding_idx
    ON code_catalog USING hnsw (embedding vector_cosine_ops);

-- Savings knowledge: patient protection laws, financial assistance rules, common
-- billing errors. Written in config/knowledge/*.md, split into sections.
CREATE TABLE IF NOT EXISTS knowledge_chunks (
    id          SERIAL PRIMARY KEY,
    doc         TEXT NOT NULL,
    title       TEXT NOT NULL,
    source_url  TEXT,
    applies_to  TEXT[] NOT NULL DEFAULT '{}',   -- e.g. {MD} or {uninsured}; empty = everyone
    text        TEXT NOT NULL,
    embedding   vector(384) NOT NULL
);
CREATE INDEX IF NOT EXISTS knowledge_chunks_embedding_idx
    ON knowledge_chunks USING hnsw (embedding vector_cosine_ops);

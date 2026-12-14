"""Nearest-neighbour queries against pgvector (cosine similarity)."""

from __future__ import annotations

from psycopg.rows import dict_row

from .embed import to_pgvector


def nearest_codes(conn, vector: list[float], k: int = 5) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT code, code_type, description, hospitals,
                      1 - (embedding <=> %(v)s::vector) AS score
               FROM code_catalog
               ORDER BY embedding <=> %(v)s::vector
               LIMIT %(k)s""",
            {"v": to_pgvector(vector), "k": k},
        )
        return cur.fetchall()


def nearest_knowledge(conn, vector: list[float], tags: list[str], k: int = 4) -> list[dict]:
    """Chunks that apply to everyone, or to one of `tags` (state codes, coverage type)."""
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """SELECT id, title, source_url, text,
                      1 - (embedding <=> %(v)s::vector) AS score
               FROM knowledge_chunks
               WHERE applies_to = '{}' OR applies_to && %(tags)s
               ORDER BY embedding <=> %(v)s::vector
               LIMIT %(k)s""",
            {"v": to_pgvector(vector), "tags": tags, "k": k},
        )
        return cur.fetchall()

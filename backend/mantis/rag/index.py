"""Build the vector database: embed billing-code descriptions and the savings
knowledge base, and load both into Postgres (pgvector)."""

from __future__ import annotations

import time
from pathlib import Path

import duckdb

from .embed import Embedder, to_pgvector
from .knowledge import Chunk, load_knowledge

# Up to this many different wordings per code, most widely used first.
WORDINGS_PER_CODE = 4
CODE_TYPES = ("CPT", "HCPCS", "MS-DRG")


def catalog_rows(prices_dir: Path) -> list[tuple[str, str, str, int]]:
    """(code, code_type, description, hospitals) from every loaded price file."""
    glob = str(prices_dir / "*.parquet")
    return duckdb.sql(f"""
        WITH d AS (
            SELECT code, code_type, trim(description) AS description,
                   count(DISTINCT hospital_id) AS hospitals
            FROM read_parquet('{glob}')
            WHERE code_type IN {CODE_TYPES} AND code IS NOT NULL
              AND description IS NOT NULL AND length(trim(description)) > 2
            GROUP BY ALL
        ), ranked AS (
            SELECT *, row_number() OVER (
                PARTITION BY code_type, code ORDER BY hospitals DESC, length(description)
            ) AS rn
            FROM d
        )
        SELECT code, code_type, description, hospitals FROM ranked
        WHERE rn <= {WORDINGS_PER_CODE}
        ORDER BY code_type, code, rn
    """).fetchall()


def index_codes(conn, embedder: Embedder, prices_dir: Path, log=print) -> int:
    rows = catalog_rows(prices_dir)
    log(f"embedding {len(rows):,} code descriptions")
    start = time.time()
    vectors = embedder.passages([f"{r[2]} ({r[1]} {r[0]})" for r in rows])
    log(f"embedded in {time.time() - start:.0f}s")
    with conn.cursor() as cur:
        cur.execute("TRUNCATE code_catalog RESTART IDENTITY")
        with cur.copy(
            "COPY code_catalog (code, code_type, description, hospitals, embedding) FROM STDIN"
        ) as copy:
            for (code, code_type, desc, hospitals), vec in zip(rows, vectors, strict=True):
                copy.write_row((code, code_type, desc, hospitals, to_pgvector(vec)))
    conn.commit()
    return len(rows)


def index_knowledge(conn, embedder: Embedder, folder: Path) -> int:
    chunks: list[Chunk] = load_knowledge(folder)
    vectors = embedder.passages([c.embedding_text() for c in chunks])
    with conn.cursor() as cur:
        cur.execute("TRUNCATE knowledge_chunks RESTART IDENTITY")
        for c, vec in zip(chunks, vectors, strict=True):
            cur.execute(
                """INSERT INTO knowledge_chunks
                       (doc, title, source_url, applies_to, text, embedding)
                   VALUES (%s, %s, %s, %s, %s, %s::vector)""",
                (c.doc, c.title, c.source_url, c.applies_to, c.text, to_pgvector(vec)),
            )
    conn.commit()
    return len(chunks)

"""Postgres access: the operational database.

Two databases, two jobs:
* DuckDB over Parquet = analytics on millions of price rows (fast scans/aggregates).
* Postgres = small, frequently-updated records: hospitals, ingest runs,
  quality issues, and the searchable procedure catalog.
"""

from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from .config import HospitalConfig, Procedure


@contextmanager
def connect(database_url: str):
    with psycopg.connect(database_url, autocommit=False) as conn:
        yield conn


def upsert_hospitals(conn, metro: str, hospitals: list[HospitalConfig]) -> None:
    with conn.cursor() as cur:
        for h in hospitals:
            cur.execute(
                """
                INSERT INTO hospitals (id, name, metro, website, city, state, lat, lon)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (id) DO UPDATE SET
                  name = EXCLUDED.name, metro = EXCLUDED.metro, website = EXCLUDED.website,
                  city = EXCLUDED.city, state = EXCLUDED.state,
                  lat = EXCLUDED.lat, lon = EXCLUDED.lon
                """,
                (h.id, h.name, metro, h.website, h.city, h.state, h.lat, h.lon),
            )
    conn.commit()


def upsert_procedures(conn, procedures: list[Procedure]) -> None:
    with conn.cursor() as cur:
        for p in procedures:
            cur.execute(
                """
                INSERT INTO procedures (code, code_type, name, category)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (code, code_type) DO UPDATE SET
                  name = EXCLUDED.name, category = EXCLUDED.category
                """,
                (p.code, p.code_type, p.name, p.category),
            )
    conn.commit()


def start_run(conn, hospital_id: str, source_url: str) -> int:
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ingest_runs (hospital_id, source_url, status) "
            "VALUES (%s, %s, 'running') RETURNING id",
            (hospital_id, source_url),
        )
        run_id = cur.fetchone()[0]
    conn.commit()
    return run_id


def finish_run(conn, run_id: int, status: str, summary: dict, issues: list[dict],
               error: str | None = None) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE ingest_runs SET status = %s, finished_at = now(), summary = %s, error = %s "
            "WHERE id = %s",
            (status, json.dumps(summary), error, run_id),
        )
        for issue in issues:
            cur.execute(
                "INSERT INTO quality_issues (run_id, severity, check_name, detail) "
                "VALUES (%s, %s, %s, %s)",
                (run_id, issue["severity"], issue["check"], issue["detail"]),
            )
    conn.commit()


def search_procedures(conn, query: str, limit: int = 20) -> list[dict]:
    """Full-text search over procedure names, with code prefix match as a fallback."""
    with conn.cursor(row_factory=dict_row) as cur:
        if not query:
            cur.execute("SELECT code, code_type, name, category FROM procedures "
                        "ORDER BY category, name LIMIT %s", (limit,))
            return cur.fetchall()
        cur.execute(
            """
            SELECT code, code_type, name, category
            FROM procedures
            WHERE search @@ websearch_to_tsquery('english', %(q)s)
               OR code LIKE %(prefix)s
               OR name ILIKE %(contains)s
            ORDER BY ts_rank(search, websearch_to_tsquery('english', %(q)s)) DESC, name
            LIMIT %(limit)s
            """,
            {"q": query, "prefix": f"{query}%", "contains": f"%{query}%", "limit": limit},
        )
        return cur.fetchall()


def migrate(conn, migrations_dir: Path) -> list[str]:
    """Apply every .sql file in order. Each file is written to be safe to re-run."""
    applied = []
    for path in sorted(migrations_dir.glob("*.sql")):
        conn.execute(path.read_text())
        applied.append(path.name)
    conn.commit()
    return applied


def rag_ready(conn) -> bool:
    """True once `mantis-ingest index` has filled the vector tables."""
    row = conn.execute(
        "SELECT to_regclass('code_catalog') IS NOT NULL"
        " AND to_regclass('knowledge_chunks') IS NOT NULL"
    ).fetchone()
    if not row or not row[0]:
        return False
    return conn.execute("SELECT EXISTS (SELECT 1 FROM knowledge_chunks)").fetchone()[0]

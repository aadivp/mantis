"""Command line entry point: `mantis-ingest run | seed | migrate | index`.

Exit code is non-zero when any hospital fails, so CI and cron jobs notice.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from .. import db
from ..config import Settings, load_hospitals, load_procedures
from .pipeline import run


def main(argv: list[str] | None = None) -> int:
    settings = Settings()
    parser = argparse.ArgumentParser(prog="mantis-ingest")
    sub = parser.add_subparsers(dest="command", required=True)
    run_p = sub.add_parser("run", help="ingest every hospital in the config file")
    run_p.add_argument("--hospitals", type=Path,
                       default=settings.config_dir / "hospitals.yaml")
    run_p.add_argument("--procedures", type=Path,
                       default=settings.config_dir / "procedures.yaml")
    run_p.add_argument("--only", nargs="*", help="hospital ids to ingest (default: all)")
    seed_p = sub.add_parser("seed", help="load hospitals + procedures into Postgres")
    seed_p.add_argument("--hospitals", type=Path,
                        default=settings.config_dir / "hospitals.yaml")
    seed_p.add_argument("--procedures", type=Path,
                        default=settings.config_dir / "procedures.yaml")
    sub.add_parser("migrate", help="apply db/migrations/*.sql to Postgres")
    index_p = sub.add_parser("index", help="build the vector database (codes + knowledge)")
    index_p.add_argument("--only", choices=["codes", "knowledge"],
                         help="rebuild just one of the two indexes")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if args.command == "seed":
        return seed(settings, args.hospitals, args.procedures)
    if args.command == "migrate":
        return migrate(settings)
    if args.command == "index":
        return index(settings, args.only)
    results = run(settings, args.hospitals, args.procedures, args.only)

    for r in results:
        print(json.dumps({"hospital": r.hospital_id, "status": r.status, **r.summary,
                          "issues": r.issues, "error": r.error}))
    failed = [r.hospital_id for r in results if r.status == "failed"]
    if failed:
        print(f"FAILED: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


def seed(settings: Settings, hospitals_file: Path, procedures_file: Path) -> int:
    if not settings.database_url:
        print("DATABASE_URL is not set; nothing to seed", file=sys.stderr)
        return 1
    metro, hospitals = load_hospitals(hospitals_file)
    with db.connect(settings.database_url) as conn:
        db.upsert_hospitals(conn, metro, hospitals)
        procedures = load_procedures(procedures_file)
        db.upsert_procedures(conn, procedures)
    print(f"seeded {len(hospitals)} hospitals and {len(procedures)} procedures")
    return 0


def migrate(settings: Settings) -> int:
    if not settings.database_url:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 1
    with db.connect(settings.database_url) as conn:
        applied = db.migrate(conn, settings.migrations_dir)
    print(f"applied {', '.join(applied)}")
    return 0


def index(settings: Settings, only: str | None) -> int:
    """Embed billing-code descriptions and the knowledge base into pgvector."""
    from ..rag.embed import default_embedder
    from ..rag.index import index_codes, index_knowledge

    if migrate(settings):
        return 1
    embedder = default_embedder()
    with db.connect(settings.database_url) as conn:
        if only in (None, "knowledge"):
            n = index_knowledge(conn, embedder, settings.knowledge_dir)
            print(f"indexed {n} knowledge chunks")
        if only in (None, "codes"):
            n = index_codes(conn, embedder, settings.prices_dir)
            print(f"indexed {n:,} code descriptions")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

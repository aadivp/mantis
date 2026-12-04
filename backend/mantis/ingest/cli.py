"""Command line entry point: `mantis-ingest run`.

Exit code is non-zero when any hospital fails, so CI and cron jobs notice.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from ..config import Settings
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
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    results = run(settings, args.hospitals, args.procedures, args.only)

    for r in results:
        print(json.dumps({"hospital": r.hospital_id, "status": r.status, **r.summary,
                          "issues": r.issues, "error": r.error}))
    failed = [r.hospital_id for r in results if r.status == "failed"]
    if failed:
        print(f"FAILED: {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

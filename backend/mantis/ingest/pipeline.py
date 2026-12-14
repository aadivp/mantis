"""Orchestrates one ingest run over every configured hospital.

For each hospital:  discover -> download -> parse -> write Parquet + quality report.
One hospital failing never stops the others; failures are recorded and reported.
"""

from __future__ import annotations

import logging
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path

import httpx

from .. import db
from ..config import HospitalConfig, Settings, load_hospitals, load_procedures
from . import parse_csv, parse_json
from .discover import USER_AGENT, discover_mrf_urls
from .download import fetch
from .writer import write_parquet

log = logging.getLogger("mantis.ingest")


@dataclass
class HospitalResult:
    hospital_id: str
    status: str  # ok | warning | failed
    summary: dict = field(default_factory=dict)
    issues: list[dict] = field(default_factory=list)
    error: str | None = None


def parser_for(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".json":
        return parse_json.parse
    if suffix == ".csv":
        return parse_csv.parse
    if suffix in (".xlsx", ".xls"):
        raise ValueError(f"Excel price files aren't supported yet: {path.name}")
    # No useful extension: look at the first non-blank byte.
    with path.open("rb") as fh:
        head = fh.read(4096).lstrip(b"\xef\xbb\xbf \t\r\n")
    if head.startswith((b"{", b"[")):
        return parse_json.parse
    if head.startswith((b"<!doctype", b"<html", b"<!DOCTYPE", b"<HTML")):
        raise ValueError("link returned a web page, not a price file (broken or blocked link)")
    return parse_csv.parse


def resolve_source(h: HospitalConfig, client: httpx.Client, config_dir: Path) -> str:
    if h.mrf_url:
        if "://" in h.mrf_url or Path(h.mrf_url).is_absolute():
            return h.mrf_url
        return str((config_dir / h.mrf_url).resolve())  # relative paths are relative to config/
    if not h.website:
        raise ValueError("hospital needs either mrf_url or website")
    entries = discover_mrf_urls(h.website, client)
    if not entries:
        raise ValueError(f"no mrf-url found in {h.website}/cms-hpt.txt")
    # A hospital system may list several locations; match by name when possible.
    for e in entries:
        if e.get("location-name", "").lower() == h.name.lower():
            return e["mrf-url"]
    return entries[0]["mrf-url"]


def ingest_hospital(h: HospitalConfig, settings: Settings, client: httpx.Client,
                    conn=None) -> HospitalResult:
    run_id = None
    try:
        source = resolve_source(h, client, settings.config_dir)
        if conn:
            run_id = db.start_run(conn, h.id, source)
        log.info("%s: fetching %s", h.id, source)
        local = fetch(source, settings.raw_dir / h.id, client)
        rows = parser_for(local)(local, h.id)
        report = write_parquet(rows, settings.prices_dir / f"{h.id}.parquet")
        issues = report.issues()
        status = "failed" if any(i["severity"] == "error" for i in issues) else (
            "warning" if issues else "ok"
        )
        if status == "failed":
            # Don't publish a file that failed checks.
            (settings.prices_dir / f"{h.id}.parquet").unlink(missing_ok=True)
        result = HospitalResult(h.id, status, report.summary(), issues)
    except Exception as exc:  # one bad hospital must not stop the run
        log.exception("%s: ingest failed", h.id)
        result = HospitalResult(h.id, "failed", error=f"{type(exc).__name__}: {exc}")

    if conn and run_id is not None:
        db.finish_run(conn, run_id, result.status, result.summary, result.issues, result.error)
    return result


def run(settings: Settings, hospitals_file: Path, procedures_file: Path | None = None,
        only: list[str] | None = None) -> list[HospitalResult]:
    metro, hospitals = load_hospitals(hospitals_file)
    if only:
        hospitals = [h for h in hospitals if h.id in only]

    with ExitStack() as stack:
        conn = None
        if settings.database_url:
            conn = stack.enter_context(db.connect(settings.database_url))
        if conn:
            db.upsert_hospitals(conn, metro, hospitals)
            if procedures_file and procedures_file.exists():
                db.upsert_procedures(conn, load_procedures(procedures_file))
        client = stack.enter_context(httpx.Client(headers={"User-Agent": USER_AGENT}))
        return [ingest_hospital(h, settings, client, conn) for h in hospitals]

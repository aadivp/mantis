"""HTTP API (FastAPI). Run locally with:

    uvicorn mantis.api.main:app --reload

Interactive docs are generated automatically at http://localhost:8000/docs
"""

from __future__ import annotations

from contextlib import nullcontext
from typing import Annotated

from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .. import db
from ..bills import analyze as bill_analysis
from ..bills.checks import run_checks
from ..bills.match import attach_prices, find_hospital, resolve_codes
from ..bills.ocr import OCRUnavailable, UnsupportedFile, bill_text
from ..bills.parse import parse_bill_text, redact
from ..bills.schemas import ExtractedBill, PatientContext
from ..config import Settings, load_hospitals, load_procedures
from ..llm import LLMError
from ..rag.embed import default_embedder
from .store import PriceStore

MAX_UPLOAD_BYTES = 20 * 1024 * 1024


class AnalyzeRequest(BaseModel):
    bill: ExtractedBill
    context: PatientContext = PatientContext()
    hospital_id: str | None = None
    bill_text: str | None = Field(None, max_length=60_000)

DISCLAIMER = (
    "Prices are what hospitals report in their public price files. They are not a quote "
    "and not medical or billing advice. Your cost depends on your plan, deductible, and care."
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = PriceStore(settings.prices_dir)
    places = _hospital_places(settings)
    app = FastAPI(title="Mantis API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "hospitals_loaded": len(store.hospitals())}

    @app.get("/hospitals")
    def hospitals() -> list[dict]:
        return [_with_place(h, places) for h in store.hospitals()]

    @app.get("/procedures")
    def procedures(q: str = Query("", max_length=100)) -> list[dict]:
        q = q.strip()
        if settings.database_url:
            with db.connect(settings.database_url) as conn:
                return db.search_procedures(conn, q)
        # No Postgres configured (tests, quick local runs): simple in-memory search.
        catalog = load_procedures(settings.config_dir / "procedures.yaml")
        ql = q.lower()
        return [
            {"code": p.code, "code_type": p.code_type, "name": p.name, "category": p.category}
            for p in catalog
            if not ql or ql in p.name.lower() or p.code.startswith(q) or ql in p.category.lower()
        ]

    @app.get("/prices")
    def prices(code: str = Query(..., max_length=20), code_type: str | None = None) -> dict:
        result = store.compare(code, code_type)
        result["hospitals"] = [_with_place(h, places) for h in result["hospitals"]]
        return {**result, "disclaimer": DISCLAIMER}

    @app.get("/prices/{hospital_id}")
    def hospital_prices(hospital_id: str, code: str = Query(..., max_length=20),
                        code_type: str | None = None) -> dict:
        rates = store.hospital_detail(hospital_id, code, code_type)
        if not rates and hospital_id not in {h["hospital_id"] for h in store.hospitals()}:
            raise HTTPException(404, f"unknown hospital {hospital_id!r}")
        return {"hospital_id": hospital_id, "code": code, "rates": rates,
                "disclaimer": DISCLAIMER}

    def known_hospitals() -> list[dict]:
        return [_with_place(h, places) for h in store.hospitals()]

    def rag_conn():
        """A Postgres connection if the vector tables are built, else a no-op context."""
        if not settings.database_url:
            return nullcontext(None)
        return db.connect(settings.database_url)

    @app.post("/bills/extract")
    def bills_extract(file: Annotated[UploadFile, File()]) -> dict:
        """Read an uploaded bill (PDF or photo) into text with OCR, then pull out line
        items with plain rules. No LLM is involved. Nothing is stored."""
        data = file.file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "File is larger than 20 MB.")
        try:
            text = redact(bill_text(data, file.content_type or ""))
        except UnsupportedFile as e:
            raise HTTPException(415, str(e)) from e
        except OCRUnavailable as e:
            raise HTTPException(501, str(e)) from e
        if len(text.strip()) < 20:
            raise HTTPException(422, "Mantis couldn't read any text on that file. "
                                     "Try a sharper, well-lit photo of the whole page.")
        bill = parse_bill_text(text)
        hospitals = known_hospitals()
        match, score, line = find_hospital(text, hospitals)
        bill.hospital_name = line
        return {
            "bill": bill.model_dump(),
            "text": text,
            "hospital_id": match["hospital_id"] if match else None,
            "hospital_match_score": round(score, 2),
            "hospitals": [{"hospital_id": h["hospital_id"], "display_name": h["display_name"],
                           "state": h["state"]} for h in hospitals],
        }

    @app.post("/bills/analyze")
    def bills_analyze(req: AnalyzeRequest) -> dict:
        """Match the bill to posted prices, run rule checks, retrieve savings knowledge
        from pgvector, and have the LLM turn it all into next steps to cut the bill."""
        hospital = next((h for h in known_hospitals() if h["hospital_id"] == req.hospital_id),
                        None)
        state = (req.context.state or (hospital or {}).get("state") or "").upper() or None
        with rag_conn() as conn:
            ready = conn is not None and db.rag_ready(conn)
            embedder = default_embedder() if ready else None
            vconn = conn if ready else None
            matches = resolve_codes(req.bill, embedder, vconn, store, req.hospital_id)
            attach_prices(matches, store, req.hospital_id, req.context.insurer)
            checks = run_checks(req.bill, req.context, matches, state)
            knowledge = bill_analysis.retrieve_knowledge(vconn, embedder, checks,
                                                         req.context, state)
        try:
            analysis = bill_analysis.analyze(req.bill, req.context, hospital, matches,
                                             checks, knowledge, bill_text=req.bill_text)
        except LLMError as e:
            raise HTTPException(502, str(e)) from e
        return {
            "analysis": analysis.model_dump(),
            "hospital": hospital,
            "matches": [m.model_dump() for m in matches],
            "checks": [c.model_dump() for c in checks],
            "knowledge": [k.model_dump() for k in knowledge],
            "rag_ready": ready,
            "disclaimer": BILL_DISCLAIMER,
        }

    return app


BILL_DISCLAIMER = (
    "Mantis is an informational tool, not legal, medical or financial advice. Your bill is "
    "read on Mantis's server; its text, with ID numbers removed, is sent to Anthropic's "
    "Claude API to write your next steps. Mantis doesn't store it."
)


def _hospital_places(settings: Settings) -> dict[str, dict]:
    """Short display names and locations from config/hospitals.yaml, keyed by hospital id.

    The names inside price files are legal entity names ("Adventist HealthCare, Inc. d.b.a
    ..."), so the site shows the config's plain name instead when it has one.
    """
    path = settings.config_dir / "hospitals.yaml"
    if not path.exists():
        return {}
    _, hospitals = load_hospitals(path)
    return {h.id: {"display_name": h.name, "city": h.city, "state": h.state} for h in hospitals}


def _with_place(row: dict, places: dict[str, dict]) -> dict:
    place = places.get(row["hospital_id"], {})
    return {
        **row,
        "display_name": place.get("display_name") or row.get("hospital_name"),
        "city": place.get("city"),
        "state": place.get("state"),
    }


app = create_app()

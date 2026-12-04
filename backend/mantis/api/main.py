"""HTTP API (FastAPI). Run locally with:

    uvicorn mantis.api.main:app --reload

Interactive docs are generated automatically at http://localhost:8000/docs
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware

from .. import db
from ..config import Settings, load_procedures
from .store import PriceStore

DISCLAIMER = (
    "Prices are what hospitals report in their public price files. They are not a quote "
    "and not medical or billing advice. Your cost depends on your plan, deductible, and care."
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    store = PriceStore(settings.prices_dir)
    app = FastAPI(title="Mantis API", version="0.1.0")
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET"],
        allow_headers=["*"],
    )

    @app.get("/health")
    def health() -> dict:
        return {"status": "ok", "hospitals_loaded": len(store.hospitals())}

    @app.get("/hospitals")
    def hospitals() -> list[dict]:
        return store.hospitals()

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
        return {**result, "disclaimer": DISCLAIMER}

    @app.get("/prices/{hospital_id}")
    def hospital_prices(hospital_id: str, code: str = Query(..., max_length=20),
                        code_type: str | None = None) -> dict:
        rates = store.hospital_detail(hospital_id, code, code_type)
        if not rates and hospital_id not in {h["hospital_id"] for h in store.hospitals()}:
            raise HTTPException(404, f"unknown hospital {hospital_id!r}")
        return {"hospital_id": hospital_id, "code": code, "rates": rates,
                "disclaimer": DISCLAIMER}

    return app


app = create_app()

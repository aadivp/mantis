"""Step 2: tie the bill to our data. Which hospital sent it, which billing code each
line is, and what the hospital publicly posts for that code."""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from ..rag.embed import Embedder
from ..rag.search import nearest_codes
from .schemas import BillLineItem, ExtractedBill, PriceMatch

# A vector match below this cosine similarity is too loose to price against.
MIN_CODE_SCORE = 0.80
_CODE_TYPES = {"CPT", "HCPCS", "MS-DRG"}
_STOP = {"the", "of", "inc", "and", "hospital", "medical", "center", "health", "healthcare",
         "university", "dba", "d.b.a", "llc"}


def _tokens(name: str) -> set[str]:
    return {t for t in re.findall(r"[a-z]+", name.lower()) if t not in _STOP}


def match_hospital(name: str | None, hospitals: list[dict]) -> tuple[dict | None, float]:
    """Best guess at which known hospital a bill's printed name refers to.

    `hospitals` rows need hospital_id, display_name and hospital_name (legal name)."""
    if not name:
        return None, 0.0
    best, best_score = None, 0.0
    wanted = _tokens(name)
    for h in hospitals:
        for candidate in filter(None, (h.get("display_name"), h.get("hospital_name"))):
            have = _tokens(candidate)
            overlap = len(wanted & have) / max(1, len(wanted | have))
            ratio = SequenceMatcher(None, name.lower(), candidate.lower()).ratio()
            score = max(overlap, ratio)
            if score > best_score:
                best, best_score = h, score
    return (best, best_score) if best_score >= 0.45 else (None, best_score)


def find_hospital(text: str, hospitals: list[dict],
                  header_lines: int = 12) -> tuple[dict | None, float, str | None]:
    """The hospital name is almost always in the first few lines of a bill: try each
    one against the known hospitals and keep the best match."""
    best, best_score, best_line = None, 0.0, None
    lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) >= 6]
    for line in lines[:header_lines]:
        match, score = match_hospital(line, hospitals)
        if match and score > best_score:
            best, best_score, best_line = match, score, line
    return best, best_score, best_line


def _printed_code(item: BillLineItem) -> tuple[str, str] | None:
    if not item.code:
        return None
    code = item.code.strip().upper()
    kind = (item.code_type or "").upper()
    if kind in _CODE_TYPES:
        return code, kind
    if kind in {"CDM", "RC", "NDC", "REVENUE"}:  # hospital-internal or non-procedure codes
        return None
    if re.fullmatch(r"\d{5}|[A-Z]\d{4}", code):  # CPT 85025 / HCPCS J1885
        return code, "CPT" if code[0].isdigit() else "HCPCS"
    return None


_WITHOUT = re.compile(r"(\bw/o\b|\bwo\b|without|\bno\b|\bnon[- ]?)", re.I)
_WITH = re.compile(r"(\bw/(?!o)|\bwith\b)", re.I)


def _rerank(query: str, hits: list[dict], posted: set[str]) -> list[dict]:
    """Embeddings blur "with" and "without" ("URINALYSIS W/O MICRO" sits right next to
    "W/MICRO"), so penalize a mismatch, and prefer codes the billing hospital posts."""
    q_without = bool(_WITHOUT.search(query))
    q_with = bool(_WITH.search(query))
    for h in hits:
        adjusted = float(h["score"])
        c_without = bool(_WITHOUT.search(h["description"]))
        c_with = bool(_WITH.search(h["description"]))
        if (q_without and c_with and not c_without) or (q_with and c_without and not q_without):
            adjusted -= 0.1
        if h["code"] in posted:
            adjusted += 0.03
        h["adjusted"] = adjusted
    return sorted(hits, key=lambda h: h["adjusted"], reverse=True)


def resolve_codes(bill: ExtractedBill, embedder: Embedder | None, conn,
                  store=None, hospital_id: str | None = None) -> list[PriceMatch]:
    """Code for each line, from the most to the least reliable source:
    1. printed on the bill
    2. the same wording in the billing hospital's own price file
    3. nearest description in the pgvector code catalog (approximate)"""
    unprinted = [i.description for i in bill.line_items if not _printed_code(i)]
    by_text = store.codes_for_descriptions(hospital_id, unprinted) if store else {}

    matches = []
    for i, item in enumerate(bill.line_items):
        m = PriceMatch(line_index=i, description=item.description, billed=item.charge,
                       patient_owes=item.patient_owes, quantity=item.quantity or 1,
                       code=None, code_type=None, match_method="none")
        printed = _printed_code(item)
        exact = by_text.get(item.description.strip().lower()) if item.description else None
        if printed:
            m.code, m.code_type, m.match_method = printed[0], printed[1], "printed"
        elif exact:
            m.code, m.code_type, m.match_method = exact[0], exact[1], "hospital_text"
        elif embedder is not None and conn is not None and item.description:
            hits = nearest_codes(conn, embedder.query(item.description), k=8)
            codes = [h["code"] for h in hits]
            posted = store.hospital_codes(hospital_id, codes) if store else set()
            hits = _rerank(item.description, hits, posted)
            if hits and hits[0]["adjusted"] >= MIN_CODE_SCORE:
                hit = hits[0]
                m.code, m.code_type = hit["code"], hit["code_type"]
                m.match_method, m.match_score = "vector", round(hit["adjusted"], 3)
                m.matched_description = hit["description"]
        matches.append(m)
    return matches


def attach_prices(matches: list[PriceMatch], store, hospital_id: str | None,
                  payer: str | None) -> None:
    coded = [(m.code, m.code_type) for m in matches if m.code]
    prices = store.bill_prices(hospital_id, coded, payer) if coded else {}
    for m in matches:
        p = prices.get((m.code, m.code_type))
        if not p:
            continue
        m.hospital_gross = p["gross_max"]
        m.hospital_cash = p["cash_high"]
        m.hospital_payer_rate = p["payer_median"]
        m.hospital_payer_median = p["negotiated_median"]
        m.region_cash_min = p["region_cash_min"]
        m.region_cash_min_hospital = p["region_cash_min_hospital"]

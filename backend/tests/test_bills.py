"""Bill analysis tests. Claude and the embedding model are replaced with fakes, so
these run offline and in CI without an API key."""

import shutil
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mantis.api.main import create_app
from mantis.bills import analyze as bill_analysis
from mantis.bills.checks import fpl_percent, run_checks
from mantis.bills.match import _printed_code, match_hospital, resolve_codes
from mantis.bills.schemas import (
    Analysis,
    BillLineItem,
    ExtractedBill,
    KnowledgeChunk,
    Opportunity,
    PatientContext,
    PriceMatch,
)
from mantis.ingest.pipeline import run
from mantis.rag.knowledge import load_knowledge, parse_doc


def bill(**kw) -> ExtractedBill:
    base = dict(document_type="itemized_bill", hospital_name="Example General Hospital",
                amount_due=1500.0, line_items=[])
    return ExtractedBill(**{**base, **kw})


def opportunity(**kw) -> Opportunity:
    base = dict(category="billing_error", title="t", explanation="e",
                estimated_savings_low=10, estimated_savings_high=20, confidence="high",
                next_steps=["call"])
    return Opportunity(**{**base, **kw})


# ---- knowledge base ---------------------------------------------------------------------

def test_parse_doc_splits_sections_and_keeps_metadata():
    raw = "---\ntitle: T\nsource: https://x\napplies_to: [MD]\n---\nintro\n## A\none\n## B\ntwo\n"
    chunks = parse_doc("t", raw)
    assert [c.title for c in chunks] == ["T: A", "T: B"]
    assert chunks[0].text == "one" and chunks[0].applies_to == ["MD"]
    assert chunks[1].source_url == "https://x"


def test_real_knowledge_base_loads_with_sources(settings):
    chunks = load_knowledge(settings.knowledge_dir)
    assert len(chunks) > 20
    assert all(c.source_url and c.source_url.startswith("https://") for c in chunks)


# ---- matching ---------------------------------------------------------------------------

def test_match_hospital_handles_legal_names():
    hospitals = [
        {"hospital_id": "inova-fairfax", "display_name": "Inova Fairfax Hospital",
         "hospital_name": "Inova Health Care Services"},
        {"hospital_id": "adventist-white-oak", "display_name": "Adventist White Oak",
         "hospital_name": "Adventist HealthCare, Inc. d.b.a Adventist HealthCare White Oak"},
    ]
    match, _ = match_hospital("ADVENTIST HEALTHCARE WHITE OAK MEDICAL CENTER", hospitals)
    assert match["hospital_id"] == "adventist-white-oak"
    assert match_hospital("Some Clinic in Ohio", hospitals)[0] is None


def test_printed_code_rules():
    assert _printed_code(BillLineItem(description="x", code="85025")) == ("85025", "CPT")
    assert _printed_code(BillLineItem(description="x", code="j1885")) == ("J1885", "HCPCS")
    assert _printed_code(BillLineItem(description="x", code="470", code_type="MS-DRG")) == (
        "470", "MS-DRG")
    # A 5-digit hospital chargemaster number isn't a CPT code.
    assert _printed_code(BillLineItem(description="x", code="40012", code_type="CDM")) is None


def test_resolve_codes_without_vector_db_keeps_printed_codes_only():
    b = bill(line_items=[BillLineItem(description="MRI KNEE", code="73721", charge=4200),
                         BillLineItem(description="HC CBC W/DIFF", charge=90)])
    m = resolve_codes(b, embedder=None, conn=None)
    assert (m[0].code, m[0].match_method) == ("73721", "printed")
    assert (m[1].code, m[1].match_method) == (None, "none")


# ---- rule checks ------------------------------------------------------------------------

def test_checks_find_duplicates_cash_price_and_discharge_room():
    b = bill(visit_type="inpatient", first_service_date="2026-03-01",
             last_service_date="2026-03-03", line_items=[
                 BillLineItem(service_date="2026-03-01", description="CBC", code="85025",
                              charge=90),
                 BillLineItem(service_date="2026-03-01", description="CBC", code="85025",
                              charge=90),
                 BillLineItem(service_date="2026-03-03", description="ROOM SEMI-PRIVATE",
                              charge=3000),
                 BillLineItem(service_date="2026-03-01", description="MRI KNEE", code="73721",
                              charge=4200, patient_owes=4200),
             ])
    matches = [PriceMatch(line_index=i, description=it.description, billed=it.charge,
                          patient_owes=it.patient_owes, quantity=1, code=it.code,
                          code_type="CPT" if it.code else None,
                          match_method="printed" if it.code else "none")
               for i, it in enumerate(b.line_items)]
    matches[3].hospital_gross, matches[3].hospital_cash = 4200.0, 1050.0
    checks = run_checks(b, PatientContext(coverage="uninsured"), matches, "VA")
    kinds = {c.kind: c for c in checks}
    assert kinds["possible_duplicate"].estimated_savings == 90
    assert kinds["discharge_day_room"].line_indexes == [2]
    assert kinds["above_cash_price"].estimated_savings == 4200 - 1050
    assert "above_list_price" not in kinds  # billed exactly the list price


def test_financial_assistance_and_good_faith_estimate():
    assert round(fpl_percent(15_650, 1)) == 100
    b = bill(amount_due=2000.0)
    ctx = PatientContext(coverage="uninsured", state="MD", household_size=2,
                         annual_income=30_000, got_good_faith_estimate=True,
                         good_faith_estimate_amount=1200)
    checks = {c.kind: c for c in run_checks(b, ctx, [], "MD")}
    assert checks["financial_assistance"].title.startswith("You likely qualify for free care")
    assert checks["financial_assistance"].estimated_savings == 2000
    assert checks["good_faith_estimate"].estimated_savings == 800


# ---- analysis ---------------------------------------------------------------------------

def test_finalize_drops_unknown_citations_and_caps_totals():
    knowledge = [KnowledgeChunk(id=7, title="t", source_url=None, text="x", score=0.9)]
    analysis = Analysis(
        summary="s", amount_due=None, total_savings_low=900, total_savings_high=5000,
        opportunities=[
            opportunity(knowledge_ids=[7, 99], line_indexes=[0, 42], confidence="low"),
            opportunity(category="future_savings", confidence="high"),
            opportunity(confidence="high", estimated_savings_low=50, estimated_savings_high=1),
        ],
        plan=["Call billing"], questions_to_ask=[], dispute_letter="Dear [NAME]")
    b = bill(amount_due=1500.0, line_items=[BillLineItem(description="x")])
    out = bill_analysis.finalize(analysis, b, knowledge)
    assert out.total_savings_high == 1500 and out.amount_due == 1500
    low = next(o for o in out.opportunities if o.confidence == "low")
    assert low.knowledge_ids == [7] and low.line_indexes == [0]
    # high confidence first, future savings last, high never below low
    assert out.opportunities[0].estimated_savings_high == 50
    assert out.opportunities[-1].category == "future_savings"


def test_analyze_endpoint_end_to_end_with_fake_model(settings, monkeypatch):
    run(settings, settings.config_dir / "hospitals.demo.yaml")
    seen = {}

    def fake_analyze(b, ctx, hospital, matches, checks, knowledge, bill_text=None):
        seen.update(matches=matches, checks=checks, bill_text=bill_text)
        return Analysis(summary="ok", plan=[], amount_due=b.amount_due, total_savings_low=0,
                        total_savings_high=0, opportunities=[], questions_to_ask=[],
                        dispute_letter="")

    monkeypatch.setattr(bill_analysis, "analyze", fake_analyze)
    client = TestClient(create_app(settings))
    b = bill(amount_due=4200.0, appears_uninsured_or_self_pay=True, line_items=[
        BillLineItem(service_date="2026-03-01", description="MRI knee", code="73721",
                     charge=4200, patient_owes=4200)])
    resp = client.post("/bills/analyze", json={
        "bill": b.model_dump(), "hospital_id": "example-general",
        "context": {"coverage": "uninsured"}, "bill_text": "MRI KNEE 4,200.00"})
    assert resp.status_code == 200, resp.text
    assert seen["bill_text"] == "MRI KNEE 4,200.00"
    body = resp.json()
    assert body["rag_ready"] is False
    # Priced against the standard MRI ($1,050 cash), not the limited one ($200).
    assert body["matches"][0]["hospital_cash"] == 1050.0
    assert any(c["kind"] == "above_cash_price" and c["estimated_savings"] == 3150
               for c in body["checks"])


def test_extract_rejects_unsupported_files(settings):
    client = TestClient(create_app(settings))
    resp = client.post("/bills/extract", files={"file": ("bill.txt", b"hi", "text/plain")})
    assert resp.status_code == 415


def test_rerank_penalizes_with_without_mismatch():
    from mantis.bills.match import _rerank
    hits = [
        {"code": "81001", "description": "Urinalysis, auto W/Scope", "score": 0.95},
        {"code": "81003", "description": "Urinalysis, auto W/O scope", "score": 0.90},
    ]
    best = _rerank("HC URINALYSIS AUTO W/O SCOPE", hits, posted={"81003"})[0]
    assert best["code"] == "81003"


def test_hospital_wording_beats_vector_search(settings):
    from mantis.api.store import PriceStore
    run(settings, settings.config_dir / "hospitals.demo.yaml")
    store = PriceStore(settings.prices_dir)
    b = bill(line_items=[BillLineItem(description="mri knee without contrast", charge=4200)])
    m = resolve_codes(b, embedder=None, conn=None, store=store, hospital_id="example-general")
    assert (m[0].code, m[0].match_method) == ("73721", "hospital_text")


# ---- reading the bill without an LLM ------------------------------------------------------

SAMPLES = Path(__file__).resolve().parents[2] / "samples/bills"
SAMPLE_PDF = SAMPLES / "sample-er-bill-inova-alexandria.pdf"

OCR_STYLE_TEXT = """\
UNIVERSITY OF MARYLAND MEDICAL CENTER
Statement Date: 03/15/26   Account #: 00012345678
Patient: A Person, 1 Main St, Baltimore, MD 21201
Insurance: CareFirst BlueCross
Date of Birth: 01/02/1980   Member ID: XYZ987654321
Service Date  Description                 Charges   Ins Paid   You Owe
02/01/26  0450 99283 ER VISIT LEVEL 3    1,200.00    900.00    300.00
02/01/26  0300 85025 CBC W/DIFF            150.00    120.00     30.00
02/01/26  PHARMACY MISC                     45.10      0.00     45.10
Payment received - thank you              (100.00)
Total Charges                            1,395.10
Insurance Paid                           1,020.00
Balance Due                                $275.10
Ask us about our financial assistance program.
"""


def test_parser_reads_lines_totals_and_insurance():
    from mantis.bills.parse import parse_bill_text
    b = parse_bill_text(OCR_STYLE_TEXT)
    assert [i.code for i in b.line_items] == ["99283", "85025", None]
    er = b.line_items[0]
    assert (er.service_date, er.revenue_code, er.charge, er.patient_owes) == \
        ("2026-02-01", "0450", 1200.0, 300.0)
    assert b.line_items[2].description == "PHARMACY MISC"
    assert (b.total_charges, b.total_insurance_paid, b.amount_due) == (1395.10, 1020.0, 275.10)
    assert b.insurer_name == "CareFirst BlueCross" and not b.appears_uninsured_or_self_pay
    assert (b.account_number_last4, b.patient_state, b.visit_type) == ("5678", "MD", "emergency")
    assert b.document_type == "itemized_bill"
    assert any("financial assistance" in n for n in b.notes)


def test_redact_removes_identifiers_before_text_leaves_the_server():
    from mantis.bills.parse import redact
    out = redact(OCR_STYLE_TEXT + "SSN: 123-45-6789")
    for secret in ("00012345678", "XYZ987654321", "01/02/1980", "123-45-6789"):
        assert secret not in out
    assert "****5678" in out


def test_find_hospital_in_bill_header():
    from mantis.bills.match import find_hospital
    hospitals = [
        {"hospital_id": "umd", "display_name": "University of Maryland Medical Center"},
        {"hospital_id": "inova", "display_name": "Inova Alexandria Hospital"},
    ]
    match, score, line = find_hospital(OCR_STYLE_TEXT, hospitals)
    assert match["hospital_id"] == "umd" and line.startswith("UNIVERSITY")


def test_extract_endpoint_reads_pdf_text_layer_without_llm(settings):
    client = TestClient(create_app(settings))
    resp = client.post("/bills/extract", files={
        "file": ("bill.pdf", SAMPLE_PDF.read_bytes(), "application/pdf")})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    lines = body["bill"]["line_items"]
    assert len(lines) == 10 and body["bill"]["amount_due"] == 5002.0
    assert body["bill"]["appears_uninsured_or_self_pay"] is True
    assert "HC BLOOD COUNT COMP AUTO DIFF WBC" in body["text"]


@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract not installed")
def test_ocr_reads_a_phone_photo_of_a_bill():
    from mantis.bills.ocr import bill_text
    from mantis.bills.parse import parse_bill_text
    photo = (SAMPLES / "sample-er-bill-photo.jpg").read_bytes()
    b = parse_bill_text(bill_text(photo, "image/jpeg"))
    assert b.amount_due == 5002.0
    assert b.appears_uninsured_or_self_pay
    assert sum(1 for i in b.line_items if i.code == "85025") == 2
    assert len(b.line_items) >= 9

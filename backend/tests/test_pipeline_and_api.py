from datetime import date

from fastapi.testclient import TestClient

from mantis.api.main import create_app
from mantis.ingest.discover import parse_cms_hpt
from mantis.ingest.pipeline import run
from mantis.ingest.quality import QualityReport
from mantis.models import PriceRow


def test_parse_cms_hpt():
    text = """location-name: North Campus
source-page-url: https://example.org/prices
mrf-url: https://example.org/north.json
contact-name: A

location-name: South Campus
mrf-url: https://example.org/south.csv
location-name: No URL Campus
"""
    entries = parse_cms_hpt(text)
    assert [e["mrf-url"] for e in entries] == [
        "https://example.org/north.json",
        "https://example.org/south.csv",
    ]


def _row(**kw) -> PriceRow:
    base = dict(hospital_id="h", hospital_name="H", last_updated_on="2026-01-01",
                description="x", code="1", code_type="CPT", setting=None, modifiers=None,
                gross_charge=None, discounted_cash=None, payer_name=None, plan_name=None,
                negotiated_dollar=None, negotiated_percentage=None, negotiated_algorithm=None,
                estimated_amount=None, methodology=None, min_charge=None, max_charge=None,
                source_file="f")
    return PriceRow(**{**base, **kw})


def test_quality_flags_problems():
    report = QualityReport()
    report.observe(_row(negotiated_dollar=-5.0, payer_name="P"))
    report.observe(_row(code=None, gross_charge=9_999_999.0))
    checks = {i["check"]: i["severity"] for i in report.issues(today=date(2027, 6, 1))}
    assert checks["negative_prices"] == "error"
    assert checks["absurd_prices"] == "warning"
    assert checks["stale_file"] == "warning"
    assert QualityReport().issues() == [
        {"severity": "error", "check": "empty_file", "detail": "no price rows parsed"}
    ]


def test_end_to_end(settings):
    results = run(settings, settings.config_dir / "hospitals.demo.yaml")
    assert {r.hospital_id: r.status for r in results} == {
        "example-general": "ok",
        "lakeside-medical": "ok",
        "riverside-community": "ok",
    }

    client = TestClient(create_app(settings))
    assert client.get("/health").json()["hospitals_loaded"] == 3

    found = client.get("/procedures", params={"q": "knee"}).json()
    assert any(p["code"] == "73721" for p in found)

    body = client.get("/prices", params={"code": "73721", "code_type": "cpt"}).json()
    assert body["summary"]["hospitals"] == 3
    assert body["summary"]["negotiated_min"] == 495.0
    assert body["summary"]["negotiated_max"] == 1890.0
    # Sorted cheapest median first: Riverside (495, 1210) has the lowest median.
    assert body["hospitals"][0]["hospital_id"] == "riverside-community"

    # The limited (modifier 52) MRI at Example General ($150) must not count as the cheapest price.
    assert all(h["negotiated_min"] != 150.0 for h in body["hospitals"])

    detail = client.get("/prices/example-general", params={"code": "73721"}).json()
    assert len(detail["rates"]) == 4
    assert client.get("/prices/nope", params={"code": "73721"}).status_code == 404


def test_api_with_no_data(settings):
    client = TestClient(create_app(settings))
    assert client.get("/prices", params={"code": "73721"}).json()["hospitals"] == []

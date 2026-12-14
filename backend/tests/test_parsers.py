from mantis.ingest import parse_csv, parse_json
from mantis.models import clean_date, to_float


def test_to_float_handles_messy_money():
    assert to_float("1,234.50") == 1234.5
    assert to_float("$980") == 980.0
    assert to_float("45%") == 45.0
    assert to_float("") is None
    assert to_float("N/A") is None
    assert to_float(None) is None
    assert to_float(12) == 12.0


def test_json_parser(samples):
    rows = list(parse_json.parse(samples / "example-general_standardcharges.json", "eg"))
    assert {r.hospital_name for r in rows} == {"Example General Hospital"}

    knee = [r for r in rows if r.code == "73721" and r.modifiers is None]
    assert len(knee) == 4  # four payer/plan rates for the standard (unmodified) MRI
    limited = [r for r in rows if r.code == "73721" and r.modifiers == "52"]
    assert len(limited) == 1 and limited[0].negotiated_dollar == 150.0
    assert {r.payer_name for r in knee} == {"Acme Health", "Beacon Insurance", "Cardinal Care"}
    assert min(r.negotiated_dollar for r in knee if r.negotiated_dollar) == 610.0
    pct = next(r for r in knee if r.payer_name == "Cardinal Care")
    assert pct.negotiated_dollar is None and pct.negotiated_percentage == 45.0

    # Items with several codes produce rows for each code (CPT and the hospital's own CDM code).
    assert any(r.code == "40012345" and r.code_type == "CDM" for r in rows)

    # A charge with no payers still keeps its cash price.
    xray = [r for r in rows if r.code == "71046"]
    assert len(xray) == 1 and xray[0].discounted_cash == 95.0 and xray[0].payer_name is None


def test_csv_tall_parser(samples):
    rows = list(parse_csv.parse(samples / "lakeside-medical_standardcharges.csv", "lk"))
    assert rows[0].hospital_name == "Lakeside Medical Center"
    knee = [r for r in rows if r.code == "73721"]
    assert len(knee) == 3
    assert knee[0].gross_charge == 3900.0  # "3,900.00" parsed
    algo = next(r for r in knee if r.payer_name == "Cardinal Care")
    assert algo.negotiated_algorithm == "Per contract appendix B"


def test_csv_wide_parser(samples):
    rows = list(parse_csv.parse(samples / "riverside-community_standardcharges.csv", "rv"))
    knee = sorted((r for r in rows if r.code == "73721"), key=lambda r: r.payer_name)
    assert [(r.payer_name, r.plan_name, r.negotiated_dollar) for r in knee] == [
        ("Acme Health", "PPO", 1210.0),
        ("Beacon Insurance", "Commercial", 495.0),
    ]
    # ECG has no payer rates at all: one row with just gross/cash.
    ecg = [r for r in rows if r.code == "93000"]
    assert len(ecg) == 1 and ecg[0].payer_name is None and ecg[0].discounted_cash == 40.0


def test_clean_date_normalizes_us_dates():
    assert clean_date("9/1/2026") == "2026-09-01"
    assert clean_date("2026-03-24") == "2026-03-24"
    assert clean_date("") is None

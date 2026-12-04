"""The one normalized row shape every hospital file is converted into.

Hospitals publish in different formats (JSON, CSV "tall", CSV "wide"). Every
parser yields PriceRow objects, so everything downstream (Parquet writer,
quality checks, API) only has to understand this one shape.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

import pyarrow as pa


@dataclass(slots=True)
class PriceRow:
    hospital_id: str
    hospital_name: str | None
    last_updated_on: str | None
    description: str | None
    code: str | None
    code_type: str | None
    setting: str | None  # inpatient / outpatient / both
    modifiers: str | None
    gross_charge: float | None  # the "list price" almost nobody pays
    discounted_cash: float | None  # price if you pay cash
    payer_name: str | None  # insurer, e.g. "Aetna"
    plan_name: str | None  # specific plan, e.g. "PPO"
    negotiated_dollar: float | None  # rate negotiated with that insurer
    negotiated_percentage: float | None  # some contracts are "% of charges" instead
    negotiated_algorithm: str | None  # ...or a formula described in text
    estimated_amount: float | None
    methodology: str | None  # fee schedule, case rate, per diem, ...
    min_charge: float | None
    max_charge: float | None
    source_file: str

    def as_dict(self) -> dict:
        return asdict(self)


# Arrow schema = the column types of the Parquet files.
PRICE_SCHEMA = pa.schema(
    [
        ("hospital_id", pa.string()),
        ("hospital_name", pa.string()),
        ("last_updated_on", pa.string()),
        ("description", pa.string()),
        ("code", pa.string()),
        ("code_type", pa.string()),
        ("setting", pa.string()),
        ("modifiers", pa.string()),
        ("gross_charge", pa.float64()),
        ("discounted_cash", pa.float64()),
        ("payer_name", pa.string()),
        ("plan_name", pa.string()),
        ("negotiated_dollar", pa.float64()),
        ("negotiated_percentage", pa.float64()),
        ("negotiated_algorithm", pa.string()),
        ("estimated_amount", pa.float64()),
        ("methodology", pa.string()),
        ("min_charge", pa.float64()),
        ("max_charge", pa.float64()),
        ("source_file", pa.string()),
    ]
)

_NUMBER_JUNK = re.compile(r"[,$\s]")


def to_float(value: object) -> float | None:
    """Parse messy money values: 1234.5, "1,234.50", "$1234", "", "N/A" -> float or None."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = _NUMBER_JUNK.sub("", str(value)).rstrip("%")
    if not text:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def clean_str(value: object) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None

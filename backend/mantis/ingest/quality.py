"""Data-quality checks, computed while rows stream past (no second pass).

Hospital files are messy. Rather than trusting them, we count suspicious
things and record issues. Issues are stored in Postgres and shown in CI logs,
so a broken hospital file is noticed instead of silently showing bad prices.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from ..models import PriceRow

ABSURD_PRICE = 5_000_000.0  # above this, almost certainly a parsing error
STALE_DAYS = 400  # CMS requires updates at least yearly


@dataclass
class QualityReport:
    rows: int = 0
    rows_missing_code: int = 0
    rows_with_negotiated: int = 0
    negative_prices: int = 0
    absurd_prices: int = 0
    payers: set[str] = field(default_factory=set)
    codes: set[str] = field(default_factory=set)
    last_updated_on: str | None = None

    def observe(self, row: PriceRow) -> None:
        self.rows += 1
        self.last_updated_on = self.last_updated_on or row.last_updated_on
        if row.code:
            self.codes.add(row.code)
        else:
            self.rows_missing_code += 1
        if row.payer_name:
            self.payers.add(row.payer_name)
        if row.negotiated_dollar is not None:
            self.rows_with_negotiated += 1
        for price in (row.gross_charge, row.discounted_cash, row.negotiated_dollar):
            if price is None:
                continue
            if price < 0:
                self.negative_prices += 1
            elif price > ABSURD_PRICE:
                self.absurd_prices += 1

    def issues(self, today: date | None = None) -> list[dict]:
        """Return a list of {severity, check, detail}. 'error' fails the hospital's ingest."""
        out: list[dict] = []

        def add(severity: str, check: str, detail: str) -> None:
            out.append({"severity": severity, "check": check, "detail": detail})

        if self.rows == 0:
            add("error", "empty_file", "no price rows parsed")
            return out
        missing = self.rows_missing_code / self.rows
        if missing > 0.5:
            add("warning", "missing_codes", f"{missing:.0%} of rows have no billing code")
        if self.rows_with_negotiated == 0:
            add("warning", "no_negotiated_rates", "file has no payer-specific dollar rates")
        if self.negative_prices:
            add("error", "negative_prices", f"{self.negative_prices} negative prices")
        if self.absurd_prices:
            add("warning", "absurd_prices",
                f"{self.absurd_prices} prices above ${ABSURD_PRICE:,.0f}")
        if self.last_updated_on:
            try:
                updated = date.fromisoformat(self.last_updated_on[:10])
                age = ((today or date.today()) - updated).days
                if age > STALE_DAYS:
                    add("warning", "stale_file", f"last updated {age} days ago")
            except ValueError:
                add("warning", "bad_date", f"unparseable last_updated_on {self.last_updated_on!r}")
        return out

    def summary(self) -> dict:
        return {
            "rows": self.rows,
            "distinct_codes": len(self.codes),
            "distinct_payers": len(self.payers),
            "rows_with_negotiated": self.rows_with_negotiated,
            "last_updated_on": self.last_updated_on,
        }

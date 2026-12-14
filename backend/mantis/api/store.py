"""Price queries: DuckDB reading the Parquet files written by ingestion.

DuckDB is an in-process analytical database (like SQLite, but built for
scanning and aggregating millions of rows). There's no server to run: we point
it at data/prices/*.parquet and write SQL.
"""

from __future__ import annotations

from pathlib import Path

import duckdb

# Hospitals label the same 5-digit procedure codes as either CPT or HCPCS
# (CPT is HCPCS Level I), so searches treat them as one family.
_EQUIVALENT_CODE_TYPES = {"CPT": ["CPT", "HCPCS"], "HCPCS": ["CPT", "HCPCS"]}


def _code_types(code_type: str | None) -> list[str] | None:
    if not code_type:
        return None
    upper = code_type.upper()
    return _EQUIVALENT_CODE_TYPES.get(upper, [upper])


# Billing modifiers that make a row a different service than the standard one:
# 50 = both sides, 52 = reduced/limited, 73/74 = discontinued procedure,
# 26 = professional (doctor) component only, TC = technical component only.
# LT/RT (left/right) are kept: they're the same standard service.
NON_STANDARD_MODIFIERS = ["50", "52", "73", "74", "26", "TC"]
_STANDARD_ONLY = (
    "NOT list_has_any("
    "regexp_split_to_array(upper(coalesce(modifiers, '')), '[|,; ]+'), $nonstd)"
)


class PriceStore:
    def __init__(self, prices_dir: Path):
        self.prices_dir = prices_dir

    def _conn(self) -> duckdb.DuckDBPyConnection | None:
        if not any(self.prices_dir.glob("*.parquet")):
            return None
        conn = duckdb.connect()  # in-memory; cheap to create per request
        glob = str(self.prices_dir / "*.parquet").replace("'", "''")
        conn.execute(f"CREATE VIEW prices AS SELECT * FROM read_parquet('{glob}')")
        return conn

    @staticmethod
    def _rows(cur) -> list[dict]:
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, r, strict=True)) for r in cur.fetchall()]

    def hospitals(self) -> list[dict]:
        conn = self._conn()
        if conn is None:
            return []
        with conn:
            return self._rows(conn.execute("""
                SELECT hospital_id,
                       any_value(hospital_name)   AS hospital_name,
                       any_value(last_updated_on) AS last_updated_on,
                       count(*)                   AS price_rows,
                       count(DISTINCT payer_name) AS payers
                FROM prices GROUP BY hospital_id ORDER BY hospital_name
            """))

    def compare(self, code: str, code_type: str | None = None) -> dict:
        """One row per hospital for a procedure, cheapest median negotiated rate first."""
        conn = self._conn()
        if conn is None:
            return {"summary": None, "hospitals": []}
        params = {"code": code, "types": _code_types(code_type),
                  "nonstd": NON_STANDARD_MODIFIERS}
        where = ("code = $code AND ($types IS NULL OR list_contains($types, code_type)) AND "
                 + _STANDARD_ONLY)
        with conn:
            hospitals = self._rows(conn.execute(f"""
                SELECT hospital_id,
                       any_value(hospital_name)   AS hospital_name,
                       any_value(last_updated_on) AS last_updated_on,
                       any_value(description)     AS description,
                       min(gross_charge)          AS gross_charge,
                       min(discounted_cash)       AS cash_price,
                       min(negotiated_dollar)     AS negotiated_min,
                       median(negotiated_dollar)  AS negotiated_median,
                       max(negotiated_dollar)     AS negotiated_max,
                       count(DISTINCT coalesce(payer_name, '') || '|' || coalesce(plan_name, ''))
                         FILTER (WHERE negotiated_dollar IS NOT NULL) AS plans_with_rates
                FROM prices WHERE {where}
                GROUP BY hospital_id
                ORDER BY negotiated_median NULLS LAST, cash_price NULLS LAST
            """, params))
            summary = self._rows(conn.execute(f"""
                SELECT count(DISTINCT hospital_id) AS hospitals,
                       min(discounted_cash)        AS cash_min,
                       max(discounted_cash)        AS cash_max,
                       min(negotiated_dollar)      AS negotiated_min,
                       median(negotiated_dollar)   AS negotiated_median,
                       max(negotiated_dollar)      AS negotiated_max
                FROM prices WHERE {where}
            """, params))[0]
        return {"summary": summary if summary["hospitals"] else None, "hospitals": hospitals}

    def hospital_detail(self, hospital_id: str, code: str,
                        code_type: str | None = None) -> list[dict]:
        """Every payer/plan rate one hospital lists for one procedure."""
        conn = self._conn()
        if conn is None:
            return []
        params = {"hid": hospital_id, "code": code, "types": _code_types(code_type),
                  "nonstd": NON_STANDARD_MODIFIERS}
        with conn:
            return self._rows(conn.execute(f"""
                SELECT DISTINCT payer_name, plan_name, setting, negotiated_dollar,
                       negotiated_percentage, negotiated_algorithm, estimated_amount, methodology
                FROM prices
                WHERE hospital_id = $hid AND code = $code
                  AND ($types IS NULL OR list_contains($types, code_type))
                  AND {_STANDARD_ONLY}
                  AND payer_name IS NOT NULL
                ORDER BY negotiated_dollar NULLS LAST, payer_name, plan_name
            """, params))

    def bill_prices(self, hospital_id: str | None, items: list[tuple[str, str | None]],
                    payer: str | None) -> dict[tuple[str, str | None], dict]:
        """Posted prices for each (code, code_type) on a bill.

        For the billing hospital: its gross (list) price, its cash price range, and the
        median rate it negotiated with the patient's insurer (matched by name). Across
        the region: the lowest posted cash price and where it is.
        """
        conn = self._conn()
        out: dict[tuple[str, str | None], dict] = {}
        if conn is None:
            return out
        with conn:
            for code, code_type in dict.fromkeys(items):
                params = {"code": code, "types": _code_types(code_type),
                          "nonstd": NON_STANDARD_MODIFIERS, "hid": hospital_id,
                          "payer": f"%{payer.strip()}%" if payer else None}
                where = ("code = $code AND ($types IS NULL OR list_contains($types, code_type))"
                         " AND " + _STANDARD_ONLY)
                here = self._rows(conn.execute(f"""
                    SELECT max(gross_charge)    AS gross_max,
                           min(discounted_cash) AS cash_low,
                           max(discounted_cash) AS cash_high,
                           median(negotiated_dollar) AS negotiated_median,
                           median(negotiated_dollar) FILTER (
                               WHERE $payer IS NOT NULL AND payer_name ILIKE $payer
                           ) AS payer_median
                    FROM prices WHERE hospital_id = $hid AND {where}
                """, params))[0]
                params.pop("hid")
                params.pop("payer")
                cheapest = self._rows(conn.execute(f"""
                    SELECT hospital_id, min(discounted_cash) AS cash
                    FROM prices WHERE {where} AND discounted_cash IS NOT NULL
                    GROUP BY hospital_id ORDER BY cash LIMIT 1
                """, params))
                out[(code, code_type)] = {
                    **here,
                    "region_cash_min": cheapest[0]["cash"] if cheapest else None,
                    "region_cash_min_hospital": cheapest[0]["hospital_id"] if cheapest else None,
                }
        return out

    def codes_for_descriptions(self, hospital_id: str | None,
                               descriptions: list[str]) -> dict[str, tuple[str, str]]:
        """Exact (case-insensitive) wording lookups in one hospital's own price file.
        Bills usually print the same chargemaster text the hospital publishes."""
        conn = self._conn()
        if conn is None or not hospital_id or not descriptions:
            return {}
        wanted = sorted({d.strip().lower() for d in descriptions if d and d.strip()})
        with conn:
            rows = conn.execute("""
                SELECT lower(trim(description)) AS d, code, code_type, count(*) AS n
                FROM prices
                WHERE hospital_id = $hid AND list_contains($wanted, lower(trim(description)))
                  AND code_type IN ('CPT', 'HCPCS', 'MS-DRG')
                GROUP BY ALL ORDER BY n DESC
            """, {"hid": hospital_id, "wanted": wanted}).fetchall()
        out: dict[str, tuple[str, str]] = {}
        for d, code, code_type, _ in rows:
            out.setdefault(d, (code, code_type))
        return out

    def hospital_codes(self, hospital_id: str | None, codes: list[str]) -> set[str]:
        """Which of `codes` this hospital posts a price for."""
        conn = self._conn()
        if conn is None or not hospital_id or not codes:
            return set()
        with conn:
            rows = conn.execute(
                "SELECT DISTINCT code FROM prices WHERE hospital_id = $hid"
                " AND list_contains($codes, code)",
                {"hid": hospital_id, "codes": sorted(set(codes))}).fetchall()
        return {r[0] for r in rows}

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

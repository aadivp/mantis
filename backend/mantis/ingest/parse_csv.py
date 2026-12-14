"""Streaming parser for the CMS standard-charges CSV templates (v2.x).

Every CMS CSV starts with three header rows:

    row 1: metadata keys     hospital_name, last_updated_on, version, ...
    row 2: metadata values   Example General, 2026-01-01, 2.0.0, ...
    row 3: column headers for the data rows below

There are two layouts:

* "tall": one row per (item, payer, plan). Has payer_name / plan_name columns.
* "wide": one row per item, one *column group* per payer+plan, e.g.
      standard_charge|Aetna|PPO|negotiated_dollar
      standard_charge|Aetna|PPO|methodology
      estimated_amount|Aetna|PPO

Both are converted to the same PriceRow shape.
"""

from __future__ import annotations

import csv
import re
from collections.abc import Iterator
from pathlib import Path

from ..models import PriceRow, clean_date, clean_str, to_float

_CODE_COL = re.compile(r"^code\|(\d+)$")
_CODE_TYPE_COL = re.compile(r"^code\|(\d+)\|type$")


def parse(path: Path, hospital_id: str) -> Iterator[PriceRow]:
    # utf-8-sig strips the byte-order mark some Excel exports add.
    with path.open(newline="", encoding="utf-8-sig", errors="replace") as fh:
        reader = csv.reader(fh)
        meta_keys = [k.strip().lower() for k in next(reader)]
        meta_vals = next(reader)
        meta = dict(zip(meta_keys, meta_vals, strict=False))
        header = [h.strip() for h in next(reader)]
        lower = [h.lower() for h in header]

        ctx = _Context(
            hospital_id=hospital_id,
            hospital_name=clean_str(meta.get("hospital_name")),
            last_updated=clean_date(meta.get("last_updated_on")),
            source=path.name,
            col={name: i for i, name in enumerate(lower)},
            code_cols=_code_columns(lower),
        )

        if "payer_name" in ctx.col:
            yield from _tall(reader, ctx)
        else:
            yield from _wide(reader, ctx, header)


class _Context:
    def __init__(self, **kw):
        self.__dict__.update(kw)

    def get(self, row: list[str], name: str) -> str | None:
        i = self.col.get(name)
        return row[i] if i is not None and i < len(row) else None


def _code_columns(lower: list[str]) -> list[tuple[int, int | None]]:
    """Pair each code|N column with its code|N|type column."""
    codes: dict[str, int] = {}
    types: dict[str, int] = {}
    for i, name in enumerate(lower):
        if m := _CODE_COL.match(name):
            codes[m.group(1)] = i
        elif m := _CODE_TYPE_COL.match(name):
            types[m.group(1)] = i
    return [(codes[n], types.get(n)) for n in sorted(codes, key=int)]


def _codes(row: list[str], ctx: _Context) -> list[tuple[str | None, str | None]]:
    out = []
    for ci, ti in ctx.code_cols:
        code = clean_str(row[ci]) if ci < len(row) else None
        if code:
            ctype = clean_str(row[ti]) if ti is not None and ti < len(row) else None
            out.append((code, ctype.upper() if ctype else None))
    return out or [(None, None)]


def _base(row: list[str], ctx: _Context) -> dict:
    return dict(
        hospital_id=ctx.hospital_id,
        hospital_name=ctx.hospital_name,
        last_updated_on=ctx.last_updated,
        description=clean_str(ctx.get(row, "description")),
        setting=clean_str(ctx.get(row, "setting")),
        modifiers=clean_str(ctx.get(row, "modifiers")),
        gross_charge=to_float(ctx.get(row, "standard_charge|gross")),
        discounted_cash=to_float(ctx.get(row, "standard_charge|discounted_cash")),
        min_charge=to_float(ctx.get(row, "standard_charge|min")),
        max_charge=to_float(ctx.get(row, "standard_charge|max")),
        source_file=ctx.source,
    )


def _tall(reader, ctx: _Context) -> Iterator[PriceRow]:
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue
        base = _base(row, ctx)
        for code, code_type in _codes(row, ctx):
            yield PriceRow(
                code=code,
                code_type=code_type,
                payer_name=clean_str(ctx.get(row, "payer_name")),
                plan_name=clean_str(ctx.get(row, "plan_name")),
                negotiated_dollar=to_float(ctx.get(row, "standard_charge|negotiated_dollar")),
                negotiated_percentage=to_float(
                    ctx.get(row, "standard_charge|negotiated_percentage")
                ),
                negotiated_algorithm=clean_str(
                    ctx.get(row, "standard_charge|negotiated_algorithm")
                ),
                estimated_amount=to_float(ctx.get(row, "estimated_amount")),
                methodology=clean_str(ctx.get(row, "standard_charge|methodology")),
                **base,
            )


def _wide_groups(header: list[str]) -> dict[tuple[str, str], dict[str, int]]:
    """Map (payer, plan) -> {field: column index} for wide-format payer columns."""
    groups: dict[tuple[str, str], dict[str, int]] = {}
    for i, name in enumerate(header):
        parts = [p.strip() for p in name.split("|")]
        head = parts[0].lower()
        if head == "standard_charge" and len(parts) == 4:
            field = parts[3].lower()
        elif head in ("estimated_amount", "additional_payer_notes") and len(parts) == 3:
            field = head
        else:
            continue
        groups.setdefault((parts[1], parts[2]), {})[field] = i
    return groups


def _wide(reader, ctx: _Context, header: list[str]) -> Iterator[PriceRow]:
    groups = _wide_groups(header)

    def cell(row: list[str], i: int | None) -> str | None:
        return row[i] if i is not None and i < len(row) else None

    for row in reader:
        if not any(c.strip() for c in row):
            continue
        base = _base(row, ctx)
        payer_rows = []
        for (payer, plan), cols in groups.items():
            dollar = to_float(cell(row, cols.get("negotiated_dollar")))
            pct = to_float(cell(row, cols.get("negotiated_percentage")))
            algo = clean_str(cell(row, cols.get("negotiated_algorithm")))
            if dollar is None and pct is None and algo is None:
                continue  # this payer has no rate for this item
            payer_rows.append(
                dict(
                    payer_name=payer,
                    plan_name=plan,
                    negotiated_dollar=dollar,
                    negotiated_percentage=pct,
                    negotiated_algorithm=algo,
                    estimated_amount=to_float(cell(row, cols.get("estimated_amount"))),
                    methodology=clean_str(cell(row, cols.get("methodology"))),
                )
            )
        if not payer_rows:
            payer_rows = [
                dict(
                    payer_name=None,
                    plan_name=None,
                    negotiated_dollar=None,
                    negotiated_percentage=None,
                    negotiated_algorithm=None,
                    estimated_amount=None,
                    methodology=None,
                )
            ]
        for code, code_type in _codes(row, ctx):
            for p in payer_rows:
                yield PriceRow(code=code, code_type=code_type, **p, **base)

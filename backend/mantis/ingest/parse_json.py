"""Streaming parser for the CMS standard-charges JSON template (v2.x).

Shape of the file (heavily abbreviated):

    {
      "hospital_name": "...", "last_updated_on": "2026-01-01", "version": "2.0.0",
      "standard_charge_information": [
        {
          "description": "MRI knee without contrast",
          "code_information": [{"code": "73721", "type": "CPT"}, ...],
          "standard_charges": [
            {
              "setting": "outpatient", "gross_charge": 4200, "discounted_cash": 1100,
              "minimum": 650, "maximum": 2100,
              "payers_information": [
                {"payer_name": "Aetna", "plan_name": "PPO",
                 "standard_charge_dollar": 980.5, "methodology": "fee schedule"}, ...
              ]
            }
          ]
        }, ...
      ]
    }

The array can contain millions of items, so we use ijson to walk it one item
at a time instead of json.load(), which would need the whole file in RAM.
"""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import ijson

from ..models import PriceRow, clean_date, clean_str, to_float

_META_KEYS = {"hospital_name", "last_updated_on", "version"}


def read_metadata(path: Path) -> dict[str, str]:
    """First pass: grab top-level scalars, stopping as soon as we have them all."""
    meta: dict[str, str] = {}
    with path.open("rb") as fh:
        for prefix, event, value in ijson.parse(fh):
            if prefix in _META_KEYS and event in ("string", "number"):
                meta[prefix] = str(value)
                if len(meta) == len(_META_KEYS):
                    break
    return meta


def parse(path: Path, hospital_id: str) -> Iterator[PriceRow]:
    meta = read_metadata(path)
    hospital_name = meta.get("hospital_name")
    last_updated = clean_date(meta.get("last_updated_on"))
    source = path.name

    with path.open("rb") as fh:
        for item in ijson.items(fh, "standard_charge_information.item", use_float=True):
            description = clean_str(item.get("description"))
            codes = [
                (clean_str(c.get("code")), clean_str(c.get("type")))
                for c in item.get("code_information") or []
            ] or [(None, None)]

            for charge in item.get("standard_charges") or []:
                modifiers = charge.get("modifier_code")
                if isinstance(modifiers, list):
                    modifiers = "|".join(str(m) for m in modifiers)
                base = dict(
                    setting=clean_str(charge.get("setting")),
                    modifiers=clean_str(modifiers),
                    gross_charge=to_float(charge.get("gross_charge")),
                    discounted_cash=to_float(charge.get("discounted_cash")),
                    min_charge=to_float(charge.get("minimum")),
                    max_charge=to_float(charge.get("maximum")),
                )
                # A charge with no payers still carries gross/cash prices: keep one row.
                payers = charge.get("payers_information") or [{}]

                for code, code_type in codes:
                    for p in payers:
                        yield PriceRow(
                            hospital_id=hospital_id,
                            hospital_name=hospital_name,
                            last_updated_on=last_updated,
                            description=description,
                            code=code,
                            code_type=code_type.upper() if code_type else None,
                            payer_name=clean_str(p.get("payer_name")),
                            plan_name=clean_str(p.get("plan_name")),
                            negotiated_dollar=to_float(p.get("standard_charge_dollar")),
                            negotiated_percentage=to_float(p.get("standard_charge_percentage")),
                            negotiated_algorithm=clean_str(p.get("standard_charge_algorithm")),
                            estimated_amount=to_float(p.get("estimated_amount")),
                            methodology=clean_str(p.get("methodology")),
                            source_file=source,
                            **base,
                        )

"""Step 3: rule-based red flags. These run before the LLM so the obvious, checkable
problems never depend on a model noticing them."""

from __future__ import annotations

import re
from collections import defaultdict

from .schemas import Check, ExtractedBill, PatientContext, PriceMatch

# HHS poverty guidelines for the 48 contiguous states and DC, 2025:
# $15,650 for one person plus $5,500 per additional person.
# https://aspe.hhs.gov/topics/poverty-economic-mobility/poverty-guidelines
FPL_BASE, FPL_PER_PERSON, FPL_YEAR = 15_650, 5_500, 2025

_ROOM = re.compile(r"\b(room|r&b|rm\b|bed|semi[- ]?priv|private|icu|accom)", re.I)


def fpl_percent(income: float | None, household: int | None) -> float | None:
    if income is None or not household or household < 1:
        return None
    return 100 * income / (FPL_BASE + FPL_PER_PERSON * (household - 1))


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _self_pay(bill: ExtractedBill, ctx: PatientContext) -> bool:
    if ctx.coverage == "uninsured":
        return True
    if ctx.coverage == "unknown":
        return bill.appears_uninsured_or_self_pay
    return False


def run_checks(bill: ExtractedBill, ctx: PatientContext, matches: list[PriceMatch],
               hospital_state: str | None) -> list[Check]:
    checks: list[Check] = []
    items = bill.line_items

    # Duplicates: same date, same code (or same wording), same amount.
    groups: dict[tuple, list[int]] = defaultdict(list)
    for i, item in enumerate(items):
        if item.charge is None or item.charge <= 0:
            continue
        key_text = (matches[i].code or re.sub(r"\W+", " ", item.description.lower()).strip())
        groups[(item.service_date, key_text, round(item.charge, 2))].append(i)
    for (date, _, amount), idxs in groups.items():
        if len(idxs) > 1:
            extra = amount * (len(idxs) - 1)
            checks.append(Check(
                kind="possible_duplicate",
                title=f"\"{items[idxs[0]].description}\" appears {len(idxs)} times",
                detail=f"Billed {len(idxs)} times on {date or 'the same day'} for "
                       f"{_money(amount)} each. If you only received it once, "
                       f"{_money(extra)} should come off.",
                line_indexes=idxs, estimated_savings=extra))

    self_pay = _self_pay(bill, ctx)
    for m in matches:
        if m.billed is None or not m.code:
            continue
        qty = m.quantity or 1
        approx = m.match_method == "vector"
        hedge = " (code matched approximately from the description)" if approx else ""
        # A list-price breach is a strong claim, so only make it on a reliable code.
        if not approx and m.hospital_gross and m.billed > m.hospital_gross * qty * 1.01:
            over = m.billed - m.hospital_gross * qty
            checks.append(Check(
                kind="above_list_price",
                title=f"\"{m.description}\" is above the hospital's own list price",
                detail=f"Billed {_money(m.billed)}, but the hospital's published gross charge "
                       f"for {m.code_type} {m.code} is {_money(m.hospital_gross)} per unit.",
                line_indexes=[m.line_index], estimated_savings=over))
        owed = m.patient_owes if m.patient_owes is not None else m.billed
        if self_pay and m.hospital_cash and owed > m.hospital_cash * qty * 1.02:
            over = owed - m.hospital_cash * qty
            checks.append(Check(
                kind="above_cash_price",
                title=f"\"{m.description}\" costs more than the posted cash price",
                detail=f"You're asked to pay {_money(owed)}; the hospital posts a discounted "
                       f"cash price of {_money(m.hospital_cash)} for {m.code_type} {m.code}"
                       f"{hedge}.",
                line_indexes=[m.line_index], estimated_savings=over))
        if (ctx.coverage == "insured" and m.hospital_payer_rate
                and m.billed > 0 and m.patient_owes
                and m.patient_owes > m.hospital_payer_rate * qty * 1.05):
            checks.append(Check(
                kind="above_insurer_rate",
                title=f"Your share of \"{m.description}\" exceeds your insurer's whole rate",
                detail=f"You owe {_money(m.patient_owes)}, but the rate this hospital posts "
                       f"for {ctx.insurer} is {_money(m.hospital_payer_rate)} in total.",
                line_indexes=[m.line_index],
                estimated_savings=m.patient_owes - m.hospital_payer_rate * qty))
        # Only worth mentioning for services people actually shop for.
        if (m.region_cash_min and m.hospital_cash and m.hospital_cash >= 200
                and m.region_cash_min < 0.5 * m.hospital_cash):
            checks.append(Check(
                kind="cheaper_elsewhere",
                title=f"\"{m.description}\" is much cheaper nearby",
                detail=f"{m.region_cash_min_hospital} posts {_money(m.region_cash_min)} cash "
                       f"vs {_money(m.hospital_cash)} here. Worth knowing for next time.",
                line_indexes=[m.line_index], estimated_savings=0))

    # Room charge on the discharge date.
    if bill.visit_type == "inpatient" and bill.last_service_date:
        for i, item in enumerate(items):
            stayed_overnight = bill.first_service_date != bill.last_service_date
            if (item.service_date == bill.last_service_date and _ROOM.search(item.description)
                    and (item.charge or 0) > 0 and stayed_overnight):
                checks.append(Check(
                    kind="discharge_day_room",
                    title="Room charged on the day you went home",
                    detail=f"\"{item.description}\" is dated {item.service_date}, your discharge "
                           "date. Hospitals usually don't charge the room rate for that day.",
                    line_indexes=[i], estimated_savings=item.charge or 0))

    # Good Faith Estimate: $400+ over the estimate opens federal dispute resolution.
    due = bill.amount_due
    if (self_pay and ctx.got_good_faith_estimate and ctx.good_faith_estimate_amount
            and due and due - ctx.good_faith_estimate_amount >= 400):
        checks.append(Check(
            kind="good_faith_estimate",
            title="Bill is $400+ above your Good Faith Estimate",
            detail=f"You were estimated {_money(ctx.good_faith_estimate_amount)} and billed "
                   f"{_money(due)}. You can open a federal dispute within 120 days.",
            estimated_savings=due - ctx.good_faith_estimate_amount))

    # Financial assistance by income.
    pct = fpl_percent(ctx.annual_income, ctx.household_size)
    if pct is not None and due:
        state = (ctx.state or hospital_state or "").upper()
        if state == "MD" and pct <= 200:
            checks.append(Check(
                kind="financial_assistance",
                title="You likely qualify for free care under Maryland law",
                detail=f"Your income is about {pct:.0f}% of the {FPL_YEAR} federal poverty level. "
                       "Maryland hospitals must give free medically necessary care at or below "
                       "200%.", estimated_savings=due))
        elif pct <= 400:
            checks.append(Check(
                kind="financial_assistance",
                title="You may qualify for the hospital's financial assistance",
                detail=f"Your income is about {pct:.0f}% of the {FPL_YEAR} federal poverty level. "
                       "Many nonprofit hospital policies discount or forgive bills in this range.",
                estimated_savings=due * (0.75 if pct <= 200 else 0.3)))
    return checks

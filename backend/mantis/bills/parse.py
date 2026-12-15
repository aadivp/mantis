"""Step 2: pull line items and totals out of bill text with plain rules (regexes).

Hospital bills share a layout: one charge per row, a date and maybe a code on the
left, dollar amounts on the right, totals at the bottom. This catches most of it.
Anything it misses is still in the raw text, which the LLM also reads, and the
user can check the lines before analysis.
"""

from __future__ import annotations

import re

from .schemas import BillLineItem, ExtractedBill

MONEY = r"\(?-?\$?\s?\d{1,3}(?:,\d{3})*\.\d{2}\)?"
MONEY_RE = re.compile(MONEY)
TRAILING_MONEY = re.compile(rf"(?:\s+{MONEY})+\s*$")
DATE_RE = re.compile(r"\b(\d{1,2})/(\d{1,2})/(\d{2}|\d{4})\b|\b(\d{4})-(\d{2})-(\d{2})\b")
LEADING_DATE = re.compile(rf"^\s*(?:{DATE_RE.pattern})(?:\s*-\s*(?:{DATE_RE.pattern}))?")
REVENUE = re.compile(r"^\s*(0\d{3})\b")
CPT = re.compile(r"^\s*(\d{4}[0-9FTU])\b")
HCPCS = re.compile(r"^\s*([A-V]\d{4})\b")
DRG = re.compile(r"^\s*(?:MS-?)?DRG\s*(\d{3})\b", re.I)
QTY = re.compile(r"\s(\d{1,3}(?:\.\d+)?)\s*$")

# Rows with these words are totals or payments, not charges.
SUMMARY_WORDS = re.compile(
    r"\b(total|subtotal|balance|amount due|due by|payment|paid|adjust|discount|credit|"
    r"previous|you owe|please pay|statement|write[- ]?off)", re.I)
AMOUNT_DUE = re.compile(
    r"(amount\s+due|balance\s+due|total\s+due|patient\s+(?:balance|responsibility)|"
    r"you\s+owe|please\s+pay|pay\s+this\s+amount|new\s+balance)", re.I)
TOTAL_CHARGES = re.compile(r"total\s+(?:hospital\s+)?charges", re.I)
INSURANCE_PAID = re.compile(r"(insurance|plan)\s+(payments?|paid)", re.I)
ADJUSTMENTS = re.compile(r"adjustments?|discounts?", re.I)
SELF_PAY = re.compile(r"self[- ]?pay|uninsured|no insurance|insurance:\s*none", re.I)
INSURER = re.compile(r"(?:insurance|insurer|payer|plan)\s*(?:name)?\s*:\s*([A-Za-z][^\n:]{2,40})",
                     re.I)
ACCOUNT = re.compile(r"(?:account|acct)\.?\s*(?:number|no\.?|#)?\s*:?\s*[*xX#-]*\s*(\d[\d-]{3,})",
                     re.I)
PATIENT_STATE = re.compile(
    r"(?:guarantor|patient|bill to|mail to|responsible party).*?,\s*([A-Z]{2})\s+\d{5}", re.I)
STATEMENT_DATE = re.compile(r"statement\s+date\s*:?\s*", re.I)
NOTE_WORDS = re.compile(
    r"collection|financial assistance|charity|payment plan|out[- ]of[- ]network|"
    r"not a bill|appeal|good faith estimate|credit report", re.I)


def parse_bill_text(text: str) -> ExtractedBill:
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    items = [item for ln in lines if (item := _line_item(ln))]

    lower = text.lower()
    if "explanation of benefits" in lower or "this is not a bill" in lower:
        doc_type = "eob"
    elif len(items) >= 3:
        doc_type = "itemized_bill"
    elif items or AMOUNT_DUE.search(text):
        doc_type = "summary_bill"
    else:
        doc_type = "other"

    self_pay = bool(SELF_PAY.search(text))
    insurer = None
    if not self_pay and (m := INSURER.search(text)):
        insurer = m.group(1).strip(" -")
    dates = sorted(d for i in items if (d := i.service_date))

    return ExtractedBill(
        document_type=doc_type,
        patient_state=m.group(1).upper() if (m := PATIENT_STATE.search(text)) else None,
        account_number_last4=_last4(text),
        statement_date=_date_after(STATEMENT_DATE, text),
        first_service_date=dates[0] if dates else None,
        last_service_date=dates[-1] if dates else None,
        visit_type=_visit_type(lower),
        insurer_name=insurer,
        appears_uninsured_or_self_pay=self_pay,
        total_charges=_amount_on(lines, TOTAL_CHARGES),
        total_insurance_paid=_amount_on(lines, INSURANCE_PAID),
        total_adjustments=_amount_on(lines, ADJUSTMENTS),
        amount_due=_amount_on(lines, AMOUNT_DUE, last=True),
        line_items=items,
        notes=[ln for ln in lines if NOTE_WORDS.search(ln)][:8],
    )


def _line_item(line: str) -> BillLineItem | None:
    """A charge row has a description and at least one dollar amount at the end, and
    starts with a date or a code (so headers and addresses don't count)."""
    tail = TRAILING_MONEY.search(line)
    if not tail or SUMMARY_WORDS.search(line):
        return None
    amounts = [_money(a) for a in MONEY_RE.findall(tail.group(0))]
    rest = line[:tail.start()]

    date = None
    if m := LEADING_DATE.match(rest):
        date = _iso(m)
        rest = rest[m.end():]
    revenue = None
    if m := REVENUE.match(rest):
        revenue, rest = m.group(1), rest[m.end():]
    code = code_type = None
    for pattern, kind in ((CPT, "CPT"), (HCPCS, "HCPCS"), (DRG, "MS-DRG")):
        if m := pattern.match(rest):
            code, code_type, rest = m.group(1), kind, rest[m.end():]
            break
    if date is None and code is None and revenue is None:
        return None

    rest = _strip_ocr_noise(rest)
    quantity = 1.0
    if m := QTY.search(rest):
        quantity, rest = float(m.group(1)), rest[:m.start()]
    description = re.sub(r"\s{2,}", " ", rest).strip(" -|:")
    if len(description) < 3 or not re.search(r"[A-Za-z]{2}", description):
        return None

    # One amount: the charge. Several (charge, insurance paid, adjustment, you owe):
    # the first is the charge and the last is what the patient owes.
    charge = amounts[0]
    owes = amounts[-1] if len(amounts) > 1 else charge
    return BillLineItem(service_date=date, description=description, code=code,
                        code_type=code_type, revenue_code=revenue, quantity=quantity or 1,
                        charge=charge, patient_owes=owes)


_NOISE = re.compile(r"\s+(?:[^A-Za-z0-9\s]+|[A-Za-z0-9]?[a-z][A-Za-z0-9!]?)$")


def _strip_ocr_noise(text: str) -> str:
    """OCR turns faint table cells into stray marks ("= ", "z4", "& §"). Drop short
    trailing tokens that are punctuation or contain lowercase; bill text is uppercase
    or numeric in those columns."""
    text = text.rstrip()
    while m := _NOISE.search(text):
        text = text[:m.start()].rstrip()
    return text


def _money(s: str) -> float:
    negative = s.startswith("(") or "-" in s
    value = float(re.sub(r"[^\d.]", "", s))
    return -value if negative else value


def _amount_on(lines: list[str], label: re.Pattern, last: bool = False) -> float | None:
    """The dollar amount on the line with this label (or the line right after it)."""
    found = None
    for i, ln in enumerate(lines):
        if not label.search(ln):
            continue
        amounts = MONEY_RE.findall(ln[label.search(ln).end():])
        if not amounts and i + 1 < len(lines):
            amounts = MONEY_RE.findall(lines[i + 1])
        if amounts:
            found = abs(_money(amounts[-1]))
            if not last:
                return found
    return found


def _iso(m: re.Match) -> str | None:
    g = m.groups()
    if g[3]:
        return f"{g[3]}-{g[4]}-{g[5]}"
    month, day, year = int(g[0]), int(g[1]), g[2]
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    year = int(year) + 2000 if len(year) == 2 else int(year)
    return f"{year:04d}-{month:02d}-{day:02d}"


def _date_after(label: re.Pattern, text: str) -> str | None:
    if m := label.search(text):
        if d := DATE_RE.match(text, m.end()):
            return _iso(d)
    return None


def _last4(text: str) -> str | None:
    if m := ACCOUNT.search(text):
        digits = re.sub(r"\D", "", m.group(1))
        return digits[-4:] if len(digits) >= 4 else None
    return None


def _visit_type(lower: str) -> str:
    if re.search(r"emergency|\bed visit\b|\ber visit\b|e&m ed\b", lower):
        return "emergency"
    if re.search(r"inpatient|admission|admit date|room and board|r&b", lower):
        return "inpatient"
    if "outpatient" in lower:
        return "outpatient"
    return "unknown"


# ---- Privacy: strip identifiers before the text leaves this server -------------------

REDACTIONS = [
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN REMOVED]"),
    (re.compile(r"((?:date of birth|birth ?date|dob)\s*:?\s*)\S+", re.I), r"\1[REMOVED]"),
    (re.compile(r"((?:member|subscriber|policy|group|insurance)\s*(?:id|#|number|no\.?)\s*:?\s*)"
                r"[A-Z0-9-]{4,}", re.I), r"\1[REMOVED]"),
    (re.compile(r"((?:account|acct)\.?\s*(?:number|no\.?|#)?\s*:?\s*)[*xX#-]*[\d-]*?(\d{4})\b",
                re.I), r"\1****\2"),
]


def redact(text: str) -> str:
    for pattern, replacement in REDACTIONS:
        text = pattern.sub(replacement, text)
    return text

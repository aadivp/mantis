"""Step 1: read a hospital bill (PDF or photo) into structured line items."""

from __future__ import annotations

import base64

from .. import llm
from .schemas import ExtractedBill

SUPPORTED = {
    "application/pdf": "document",
    "image/png": "image",
    "image/jpeg": "image",
    "image/webp": "image",
    "image/gif": "image",
}

SYSTEM = """You read US hospital bills, itemized statements and insurance Explanation \
of Benefits (EOB) documents and transcribe them into structured data.

Rules:
- Transcribe; never invent. Leave a field null if it isn't on the document.
- One line_items entry per printed charge line, in the order printed. Keep the \
description text exactly as printed, including the hospital's abbreviations.
- Put a CPT/HCPCS code in `code` only if it's printed. Revenue codes (3-4 digits, \
e.g. 0450) go in `revenue_code`, not `code`.
- Money is a plain number in dollars. Credits and adjustments are positive numbers \
in the adjustments fields.
- Dates are YYYY-MM-DD.
- Record collections language, financial assistance notices, out-of-network or \
"balance due after insurance" wording in `notes`.
- Only record the last 4 digits of any account number. Never copy full account \
numbers, SSNs, dates of birth or member IDs."""


class UnsupportedFile(ValueError):
    pass


def extract_bill(data: bytes, media_type: str) -> ExtractedBill:
    kind = SUPPORTED.get(media_type)
    if kind is None:
        raise UnsupportedFile("Upload a PDF, PNG, JPEG, WEBP or GIF of your bill.")
    encoded = base64.standard_b64encode(data).decode("ascii")
    block = {
        "type": kind,
        "source": {"type": "base64", "media_type": media_type, "data": encoded},
    }
    return llm.structured(
        schema=ExtractedBill,
        system=SYSTEM,
        content=[block, {"type": "text", "text": "Transcribe this bill."}],
        effort="medium",
    )

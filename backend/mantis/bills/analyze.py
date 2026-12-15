"""Step 4: retrieval-augmented analysis. This is the only LLM step. Gather the
evidence (bill text, posted prices, rule checks, relevant savings knowledge from
pgvector) and have the LLM turn it into next steps that cut the bill, citing only
what it was given."""

from __future__ import annotations

import json
from collections.abc import Callable

from .. import llm
from ..rag.embed import Embedder
from ..rag.search import nearest_knowledge
from .schemas import (
    Analysis,
    Check,
    ExtractedBill,
    KnowledgeChunk,
    PatientContext,
    PriceMatch,
)

# Searches run for every bill; check-specific searches are added below.
BASE_QUERIES = [
    "how to find and dispute errors on a hospital bill",
    "financial assistance and charity care eligibility for hospital bills",
    "negotiating a hospital bill and payment plans",
]
CHECK_QUERIES = {
    "possible_duplicate": "duplicate charges billed twice on a hospital bill",
    "above_list_price": "charge higher than the hospital's published gross charge",
    "above_cash_price":
        "uninsured patient billed above the hospital's posted discounted cash price",
    "above_insurer_rate": "patient billed more than the insurer's negotiated rate balance billing",
    "discharge_day_room": "room charge on the day of discharge",
    "good_faith_estimate": "bill exceeds the good faith estimate by $400 dispute",
    "financial_assistance": "income-based free or discounted hospital care",
    "cheaper_elsewhere": "comparing hospital prices before planned care",
}
COVERAGE_QUERIES = {
    "uninsured": "uninsured self-pay patient rights and discounts",
    "insured": "check hospital bill against explanation of benefits and appeal denials",
    "medicare": "Medicare cost sharing and appeals",
    "medicaid": "Medicaid patients billed for covered services",
}

SYSTEM = """You are Mantis, a hospital bill advocate for patients in DC, Maryland and \
Virginia. Your job is to work out how this patient can pay less, and tell them exactly \
what to do next.

You're given:
- bill_text: the bill as read by OCR. It may contain recognition errors.
- bill: line items and totals pulled from that text by simple rules. They can miss \
or mangle lines; use bill_text to correct them, and say so if something important \
is unreadable.
- what the patient told us, each line matched to the hospital's own published \
prices, rule-based red flags, and excerpts from a vetted knowledge base, each with an id.

How to work:
- Base every opportunity on the evidence provided. Cite knowledge excerpts by id in \
knowledge_ids. Never cite laws, programs, phone numbers or dollar figures that aren't \
in the evidence.
- Treat the rule-based checks as leads, not conclusions: keep the ones the evidence \
supports, explain them plainly, and merge or drop ones that overlap.
- Line items matched by "vector" search are approximate (see match_score); say so \
when a finding depends on one, and lower confidence.
- Savings estimates are dollars off what the patient owes. Never exceed the amount \
due. Give a range: low is what's very likely, high is the best realistic outcome. \
Overlapping opportunities shouldn't double count in the totals. Use 0 for \
future_savings in the totals.
- `plan` is the heart of the answer: the patient's next steps in order, most money \
and least effort first (for example: call billing and ask for X, apply for Y, don't \
pay until Z). Each step is one short sentence starting with a verb.
- Always consider: asking for an itemized bill, financial assistance, and payment \
terms. Don't pad with generic advice that doesn't fit this bill.
- Write for someone who has never read a hospital bill. Short sentences, no jargon \
without explanation.
- The dispute letter goes to the hospital billing office, lists each disputed charge \
with its date and amount, asks for an itemized bill and a hold on collections while \
it's reviewed, and uses [BRACKETS] for the patient's name, address and account number.
- This is not legal advice; put that in caveats once."""


def retrieve_knowledge(conn, embedder: Embedder | None, checks: list[Check],
                       ctx: PatientContext, state: str | None,
                       per_query: int = 3, limit: int = 10) -> list[KnowledgeChunk]:
    if conn is None or embedder is None:
        return []
    queries = list(BASE_QUERIES)
    queries += [CHECK_QUERIES[c.kind] for c in checks if c.kind in CHECK_QUERIES]
    if ctx.coverage in COVERAGE_QUERIES:
        queries.append(COVERAGE_QUERIES[ctx.coverage])
    if state:
        queries.append(f"{state} hospital billing rules and assistance programs")
    tags = [t for t in (state, ctx.coverage) if t]

    best: dict[int, dict] = {}
    for q in dict.fromkeys(queries):
        for row in nearest_knowledge(conn, embedder.query(q), tags, k=per_query):
            if row["id"] not in best or row["score"] > best[row["id"]]["score"]:
                best[row["id"]] = row
    ranked = sorted(best.values(), key=lambda r: r["score"], reverse=True)[:limit]
    return [KnowledgeChunk(id=r["id"], title=r["title"], source_url=r["source_url"],
                           text=r["text"], score=round(float(r["score"]), 3)) for r in ranked]


def build_prompt(bill: ExtractedBill, ctx: PatientContext, hospital: dict | None,
                 matches: list[PriceMatch], checks: list[Check],
                 knowledge: list[KnowledgeChunk], bill_text: str | None = None) -> str:
    evidence = {
        "patient": ctx.model_dump(exclude_none=True),
        "hospital": hospital,
        "bill": bill.model_dump(exclude_none=True),
        "price_matches": [m.model_dump(exclude_none=True) for m in matches if m.code],
        "unmatched_lines": [m.line_index for m in matches if not m.code],
        "rule_checks": [c.model_dump() for c in checks],
    }
    sources = "\n\n".join(
        f'<excerpt id="{k.id}" title="{k.title}" source="{k.source_url or ""}">\n'
        f"{k.text}\n</excerpt>" for k in knowledge
    ) or "(no knowledge excerpts available)"
    text = f"<bill_text>\n{bill_text.strip()}\n</bill_text>\n\n" if bill_text else ""
    return (
        f"<knowledge>\n{sources}\n</knowledge>\n\n{text}"
        f"<evidence>\n{json.dumps(evidence, indent=1, default=str)}\n</evidence>\n\n"
        "Work out how this patient can lower what they owe, and what to do next."
    )


def finalize(analysis: Analysis, bill: ExtractedBill, knowledge: list[KnowledgeChunk]) -> Analysis:
    """Keep the model honest: drop citations to excerpts it wasn't given and make the
    totals consistent with the opportunities and the amount due."""
    known = {k.id for k in knowledge}
    n_lines = len(bill.line_items)
    for opp in analysis.opportunities:
        opp.knowledge_ids = [i for i in opp.knowledge_ids if i in known]
        opp.line_indexes = [i for i in opp.line_indexes if 0 <= i < n_lines]
        opp.estimated_savings_low = max(0.0, opp.estimated_savings_low)
        opp.estimated_savings_high = max(opp.estimated_savings_low, opp.estimated_savings_high)
    due = bill.amount_due
    if due is not None:
        analysis.amount_due = due
        analysis.total_savings_low = min(max(0.0, analysis.total_savings_low), due)
        analysis.total_savings_high = min(max(analysis.total_savings_low,
                                              analysis.total_savings_high), due)
    rank = {"high": 0, "medium": 1, "low": 2}
    analysis.opportunities.sort(key=lambda o: (o.category == "future_savings",
                                               rank[o.confidence], -o.estimated_savings_high))
    return analysis


def analyze(bill: ExtractedBill, ctx: PatientContext, hospital: dict | None,
            matches: list[PriceMatch], checks: list[Check], knowledge: list[KnowledgeChunk],
            bill_text: str | None = None,
            ask: Callable[..., Analysis] = llm.structured) -> Analysis:
    analysis = ask(
        schema=Analysis,
        system=SYSTEM,
        content=[{"type": "text",
                  "text": build_prompt(bill, ctx, hospital, matches, checks,
                                              knowledge, bill_text)}],
        effort="high",
        max_tokens=32000,
    )
    return finalize(analysis, bill, knowledge)

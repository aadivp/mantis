"""Data shapes for bill analysis. `Analysis` is also the JSON schema the LLM must
answer in (structured outputs), so keep it simple."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

# ---- What the rules read off the bill ------------------------------------------------


class BillLineItem(BaseModel):
    service_date: str | None = Field(None, description="YYYY-MM-DD if shown")
    description: str = Field(description="Line item text exactly as printed")
    code: str | None = Field(None, description="CPT/HCPCS/DRG/revenue code if printed")
    code_type: str | None = Field(None, description="CPT, HCPCS, MS-DRG, RC, NDC or CDM")
    revenue_code: str | None = None
    quantity: float = 1
    charge: float | None = Field(None, description="Total billed charge for the line")
    insurance_paid: float | None = None
    adjustments: float | None = None
    patient_owes: float | None = None


class ExtractedBill(BaseModel):
    document_type: Literal["itemized_bill", "summary_bill", "eob", "other"]
    hospital_name: str | None = None
    hospital_address: str | None = None
    patient_state: str | None = Field(None, description="Two-letter state of the patient")
    account_number_last4: str | None = None
    statement_date: str | None = None
    first_service_date: str | None = None
    last_service_date: str | None = None
    visit_type: Literal["inpatient", "outpatient", "emergency", "unknown"] = "unknown"
    insurer_name: str | None = None
    plan_name: str | None = None
    appears_uninsured_or_self_pay: bool = False
    total_charges: float | None = None
    total_insurance_paid: float | None = None
    total_adjustments: float | None = None
    amount_due: float | None = None
    due_date: str | None = None
    line_items: list[BillLineItem] = []
    notes: list[str] = Field(
        default_factory=list,
        description="Anything relevant that isn't a line item: collections notices, "
        "financial assistance mentions, out-of-network flags, payment plan offers",
    )


# ---- What the user tells us ---------------------------------------------------------


class PatientContext(BaseModel):
    coverage: Literal["insured", "uninsured", "medicare", "medicaid", "unknown"] = "unknown"
    insurer: str | None = None
    state: str | None = None
    household_size: int | None = None
    annual_income: float | None = None
    got_good_faith_estimate: bool | None = None
    good_faith_estimate_amount: float | None = None
    was_emergency: bool | None = None


# ---- What we work out before asking the model ----------------------------------------


class PriceMatch(BaseModel):
    """One bill line matched to a billing code and what hospitals post for it."""

    line_index: int
    description: str
    billed: float | None
    patient_owes: float | None
    quantity: float
    code: str | None
    code_type: str | None
    match_method: Literal["printed", "hospital_text", "vector", "none"]
    match_score: float | None = None
    matched_description: str | None = None
    hospital_gross: float | None = None
    hospital_cash: float | None = None
    hospital_payer_rate: float | None = None
    hospital_payer_median: float | None = None
    region_cash_min: float | None = None
    region_cash_min_hospital: str | None = None


class Check(BaseModel):
    """A rule-based red flag found without the LLM."""

    kind: str
    title: str
    detail: str
    line_indexes: list[int] = []
    estimated_savings: float = 0


class KnowledgeChunk(BaseModel):
    id: int
    title: str
    source_url: str | None
    text: str
    score: float


# ---- What the analysis returns -------------------------------------------------------


class Opportunity(BaseModel):
    category: Literal[
        "billing_error",
        "price_above_posted",
        "insurance_issue",
        "legal_protection",
        "financial_assistance",
        "negotiation",
        "payment_terms",
        "future_savings",
    ]
    title: str = Field(description="Short headline, e.g. 'You were charged twice for a CBC'")
    explanation: str = Field(description="2-4 plain-English sentences on why this applies")
    estimated_savings_low: float = Field(description="Conservative dollar estimate, 0 if unknown")
    estimated_savings_high: float = Field(description="Optimistic dollar estimate")
    confidence: Literal["high", "medium", "low"]
    line_indexes: list[int] = Field(default_factory=list, description="Bill lines involved")
    next_steps: list[str] = Field(description="Concrete actions, in order")
    knowledge_ids: list[int] = Field(
        default_factory=list, description="ids of the knowledge chunks that support this"
    )


class Analysis(BaseModel):
    summary: str = Field(description="2-3 sentences: what this bill is and the headline finding")
    plan: list[str] = Field(
        description="The patient's next steps to cut this bill, in the order to do them: "
        "3-7 short imperative steps that combine the opportunities below")
    amount_due: float | None
    total_savings_low: float
    total_savings_high: float
    opportunities: list[Opportunity]
    questions_to_ask: list[str] = Field(description="Questions for the billing office or insurer")
    dispute_letter: str = Field(
        description="A ready-to-send letter to the hospital billing office in plain text, "
        "with [BRACKETED] placeholders for anything we don't know"
    )
    caveats: list[str] = Field(default_factory=list)

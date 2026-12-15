"use client";

// The bill checker, shown in a sliding panel:
// 1. read   - POST /bills/extract   (OCR + simple rules pull out line items; no LLM)
// 2. confirm- the user checks the hospital and tells us about their coverage
// 3. analyze- POST /bills/analyze   (price matching + rule checks + RAG + LLM next steps)
// 4. results- savings opportunities, line-by-line prices, dispute letter

import { useEffect, useMemo, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type LineItem = {
  service_date: string | null;
  description: string;
  code: string | null;
  code_type: string | null;
  quantity: number;
  charge: number | null;
  patient_owes: number | null;
};

type Bill = {
  document_type: string;
  hospital_name: string | null;
  statement_date: string | null;
  first_service_date: string | null;
  visit_type: string;
  insurer_name: string | null;
  appears_uninsured_or_self_pay: boolean;
  total_charges: number | null;
  amount_due: number | null;
  line_items: LineItem[];
  notes: string[];
  [key: string]: unknown;
};

type HospitalOption = { hospital_id: string; display_name: string; state: string | null };

type ExtractResponse = {
  bill: Bill;
  text: string;
  hospital_id: string | null;
  hospital_match_score: number;
  hospitals: HospitalOption[];
};

type Coverage = "insured" | "uninsured" | "medicare" | "medicaid" | "unknown";

type Context = {
  coverage: Coverage;
  insurer: string;
  state: string;
  household_size: string;
  annual_income: string;
  got_good_faith_estimate: boolean;
  good_faith_estimate_amount: string;
  was_emergency: boolean;
  amount_due: string;
};

type Opportunity = {
  category: string;
  title: string;
  explanation: string;
  estimated_savings_low: number;
  estimated_savings_high: number;
  confidence: "high" | "medium" | "low";
  line_indexes: number[];
  next_steps: string[];
  knowledge_ids: number[];
};

type Match = {
  line_index: number;
  description: string;
  billed: number | null;
  quantity: number;
  code: string | null;
  code_type: string | null;
  match_method: "printed" | "vector" | "none";
  match_score: number | null;
  matched_description: string | null;
  hospital_gross: number | null;
  hospital_cash: number | null;
  hospital_payer_rate: number | null;
  region_cash_min: number | null;
};

type Knowledge = { id: number; title: string; source_url: string | null; text: string };

type AnalyzeResponse = {
  analysis: {
    summary: string;
    plan: string[];
    amount_due: number | null;
    total_savings_low: number;
    total_savings_high: number;
    opportunities: Opportunity[];
    questions_to_ask: string[];
    dispute_letter: string;
    caveats: string[];
  };
  matches: Match[];
  knowledge: Knowledge[];
  rag_ready: boolean;
  disclaimer: string;
};

type Stage =
  | { name: "reading" }
  | { name: "confirm"; data: ExtractResponse }
  | { name: "analyzing"; data: ExtractResponse }
  | { name: "results"; data: ExtractResponse; result: AnalyzeResponse }
  | { name: "error"; message: string; data?: ExtractResponse };

const CATEGORY_LABEL: Record<string, string> = {
  billing_error: "Billing error",
  price_above_posted: "Above posted price",
  insurance_issue: "Insurance",
  legal_protection: "Legal protection",
  financial_assistance: "Financial assistance",
  negotiation: "Negotiation",
  payment_terms: "Payment terms",
  future_savings: "Next time",
};

const money = (n: number | null | undefined) =>
  n == null
    ? "—"
    : n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });

const range = (lo: number, hi: number) =>
  Math.round(lo) === Math.round(hi) ? money(hi) : `${money(lo)} – ${money(hi)}`;

async function errorText(res: Response) {
  try {
    const body = await res.json();
    return typeof body.detail === "string" ? body.detail : `Error ${res.status}`;
  } catch {
    return `Error ${res.status}`;
  }
}

export default function BillFlow({ file, onClose }: { file: File; onClose: () => void }) {
  const [stage, setStage] = useState<Stage>({ name: "reading" });
  const [hospitalId, setHospitalId] = useState<string>("");
  const [ctx, setCtx] = useState<Context>({
    coverage: "unknown",
    insurer: "",
    state: "",
    household_size: "",
    annual_income: "",
    got_good_faith_estimate: false,
    good_faith_estimate_amount: "",
    was_emergency: false,
    amount_due: "",
  });

  // Read the bill as soon as a file arrives.
  useEffect(() => {
    let live = true;
    setStage({ name: "reading" });
    const form = new FormData();
    form.append("file", file);
    fetch(`${API}/bills/extract`, { method: "POST", body: form })
      .then(async (res) => {
        if (!res.ok) throw new Error(await errorText(res));
        return (await res.json()) as ExtractResponse;
      })
      .then((data) => {
        if (!live) return;
        const hospital = data.hospitals.find((h) => h.hospital_id === data.hospital_id);
        setHospitalId(data.hospital_id ?? "");
        setCtx((c) => ({
          ...c,
          coverage: data.bill.appears_uninsured_or_self_pay
            ? "uninsured"
            : data.bill.insurer_name
              ? "insured"
              : "unknown",
          insurer: data.bill.insurer_name ?? "",
          state: (data.bill.patient_state as string | null) ?? hospital?.state ?? "",
          was_emergency: data.bill.visit_type === "emergency",
          amount_due: data.bill.amount_due != null ? data.bill.amount_due.toFixed(2) : "",
        }));
        setStage({ name: "confirm", data });
      })
      .catch((e: Error) => live && setStage({ name: "error", message: e.message }));
    return () => {
      live = false;
    };
  }, [file]);

  async function analyze(data: ExtractResponse) {
    setStage({ name: "analyzing", data });
    const num = (s: string) => (s.trim() ? Number(s.replace(/[$,]/g, "")) : null);
    try {
      const res = await fetch(`${API}/bills/analyze`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          bill: { ...data.bill, amount_due: num(ctx.amount_due) ?? data.bill.amount_due },
          bill_text: data.text,
          hospital_id: hospitalId || null,
          context: {
            coverage: ctx.coverage,
            insurer: ctx.insurer || null,
            state: ctx.state || null,
            household_size: num(ctx.household_size),
            annual_income: num(ctx.annual_income),
            got_good_faith_estimate: ctx.got_good_faith_estimate,
            good_faith_estimate_amount: num(ctx.good_faith_estimate_amount),
            was_emergency: ctx.was_emergency,
          },
        }),
      });
      if (!res.ok) throw new Error(await errorText(res));
      setStage({ name: "results", data, result: await res.json() });
    } catch (e) {
      setStage({ name: "error", message: (e as Error).message, data });
    }
  }

  return (
    <>
      <div className="panel__head">
        <div>
          <p className="eyebrow">Bill check · {file.name}</p>
          <h2>{STAGE_TITLE[stage.name]}</h2>
        </div>
        <button className="icon-btn" onClick={onClose} aria-label="Close">
          ✕
        </button>
      </div>

      <Steps stage={stage.name} />

      {stage.name === "reading" && (
        <Working
          lines={["Reading the text on your bill", "Finding billing codes and amounts", "Spotting insurance and collections notes"]}
        />
      )}

      {stage.name === "confirm" && (
        <Confirm
          data={stage.data}
          hospitalId={hospitalId}
          setHospitalId={(id) => {
            setHospitalId(id);
            const h = stage.data.hospitals.find((x) => x.hospital_id === id);
            if (h?.state) setCtx((c) => ({ ...c, state: h.state ?? c.state }));
          }}
          ctx={ctx}
          setCtx={setCtx}
          onSubmit={() => analyze(stage.data)}
        />
      )}

      {stage.name === "analyzing" && (
        <Working
          lines={[
            "Matching each line to the hospital's posted prices",
            "Checking for duplicates and pricing errors",
            "Searching patient protection laws and assistance rules",
            "Writing up your savings and a dispute letter",
          ]}
        />
      )}

      {stage.name === "results" && <Results data={stage.data} result={stage.result} />}

      {stage.name === "error" && (
        <div className="notice notice--error">
          <p>{stage.message}</p>
          {stage.data ? (
            <button className="btn" onClick={() => setStage({ name: "confirm", data: stage.data! })}>
              Try again
            </button>
          ) : (
            <button className="btn" onClick={onClose}>
              Choose another file
            </button>
          )}
        </div>
      )}
    </>
  );
}

const STAGE_TITLE: Record<Stage["name"], string> = {
  reading: "Reading your bill…",
  confirm: "Check a few details",
  analyzing: "Finding savings…",
  results: "Here's where you can save",
  error: "Something went wrong",
};

function Steps({ stage }: { stage: Stage["name"] }) {
  const order = ["reading", "confirm", "analyzing", "results"];
  const at = order.indexOf(stage === "error" ? "confirm" : stage);
  return (
    <ol className="steps">
      {["Read", "Confirm", "Analyze", "Results"].map((label, i) => (
        <li key={label} className={i < at ? "done" : i === at ? "now" : ""}>
          <span>{i + 1}</span>
          {label}
        </li>
      ))}
    </ol>
  );
}

function Working({ lines }: { lines: string[] }) {
  const [i, setI] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setI((x) => Math.min(x + 1, lines.length - 1)), 5000);
    return () => clearInterval(t);
  }, [lines.length]);
  return (
    <div className="working">
      <div className="working__orb" aria-hidden="true" />
      <ul>
        {lines.map((l, n) => (
          <li key={l} className={n < i ? "done" : n === i ? "now" : ""}>
            {l}
          </li>
        ))}
      </ul>
      <p className="muted small">This usually takes under a minute.</p>
    </div>
  );
}

function Confirm({
  data,
  hospitalId,
  setHospitalId,
  ctx,
  setCtx,
  onSubmit,
}: {
  data: ExtractResponse;
  hospitalId: string;
  setHospitalId: (id: string) => void;
  ctx: Context;
  setCtx: React.Dispatch<React.SetStateAction<Context>>;
  onSubmit: () => void;
}) {
  const b = data.bill;
  const set = <K extends keyof Context>(k: K, v: Context[K]) => setCtx((c) => ({ ...c, [k]: v }));
  const selfPay = ctx.coverage === "uninsured";

  return (
    <form
      className="confirm"
      onSubmit={(e) => {
        e.preventDefault();
        onSubmit();
      }}
    >
      <div className="stats">
        <div className="stat stat--hi">
          <div className="stat__label">Amount due</div>
          <div className="stat__value">{money(b.amount_due)}</div>
        </div>
        <div className="stat">
          <div className="stat__label">Total charges</div>
          <div className="stat__value">{money(b.total_charges)}</div>
        </div>
        <div className="stat">
          <div className="stat__label">Line items</div>
          <div className="stat__value">{b.line_items.length}</div>
        </div>
      </div>

      {b.line_items.length === 0 && (
        <p className="notice">
          Mantis couldn&rsquo;t pick out individual charges, so the analysis will work from the bill&rsquo;s text.
          A clear PDF from your patient portal works best.
        </p>
      )}

      <label className="field">
        <span>Amount you owe (fix it if Mantis misread it)</span>
        <input
          inputMode="decimal"
          value={ctx.amount_due}
          onChange={(e) => set("amount_due", e.target.value)}
          placeholder="$"
        />
      </label>

      {b.document_type === "summary_bill" && (
        <p className="notice">
          This looks like a summary bill. Mantis can find more with an itemized bill, which lists every charge.
          You can ask the hospital for one for free.
        </p>
      )}

      <label className="field">
        <span>Hospital</span>
        <select value={hospitalId} onChange={(e) => setHospitalId(e.target.value)}>
          <option value="">Not listed / not sure{b.hospital_name ? ` (bill says "${b.hospital_name}")` : ""}</option>
          {data.hospitals.map((h) => (
            <option key={h.hospital_id} value={h.hospital_id}>
              {h.display_name} {h.state ? `· ${h.state}` : ""}
            </option>
          ))}
        </select>
      </label>

      <div className="field">
        <span>How was this visit covered?</span>
        <div className="segmented segmented--wrap">
          {(["insured", "uninsured", "medicare", "medicaid"] as Coverage[]).map((k) => (
            <button type="button" key={k} className={ctx.coverage === k ? "on" : ""} onClick={() => set("coverage", k)}>
              {k === "insured" ? "Private insurance" : k === "uninsured" ? "No insurance" : k[0].toUpperCase() + k.slice(1)}
            </button>
          ))}
        </div>
      </div>

      {ctx.coverage === "insured" && (
        <label className="field">
          <span>Insurance company</span>
          <input value={ctx.insurer} onChange={(e) => set("insurer", e.target.value)} placeholder="e.g. Aetna, CareFirst" />
        </label>
      )}

      <div className="field-row">
        <label className="field">
          <span>Your state</span>
          <select value={ctx.state} onChange={(e) => set("state", e.target.value)}>
            <option value="">—</option>
            <option value="DC">DC</option>
            <option value="MD">Maryland</option>
            <option value="VA">Virginia</option>
          </select>
        </label>
        <label className="field">
          <span>People in household</span>
          <input inputMode="numeric" value={ctx.household_size} onChange={(e) => set("household_size", e.target.value)} placeholder="optional" />
        </label>
        <label className="field">
          <span>Yearly household income</span>
          <input inputMode="numeric" value={ctx.annual_income} onChange={(e) => set("annual_income", e.target.value)} placeholder="optional" />
        </label>
      </div>
      <p className="muted small hint">Income lets Mantis check whether you qualify for free or discounted care. It isn't stored.</p>

      <label className="check">
        <input type="checkbox" checked={ctx.was_emergency} onChange={(e) => set("was_emergency", e.target.checked)} />
        This was an emergency visit
      </label>
      {selfPay && (
        <label className="check">
          <input
            type="checkbox"
            checked={ctx.got_good_faith_estimate}
            onChange={(e) => set("got_good_faith_estimate", e.target.checked)}
          />
          I got a written Good Faith Estimate before the visit
        </label>
      )}
      {selfPay && ctx.got_good_faith_estimate && (
        <label className="field">
          <span>Estimate amount</span>
          <input
            inputMode="numeric"
            value={ctx.good_faith_estimate_amount}
            onChange={(e) => set("good_faith_estimate_amount", e.target.value)}
            placeholder="$"
          />
        </label>
      )}

      <details className="lines">
        <summary>What Mantis read from your bill ({b.line_items.length} lines)</summary>
        <LineTable items={b.line_items} />
      </details>

      <details className="lines">
        <summary>Text Mantis read from your bill (ID numbers removed)</summary>
        <pre className="rawtext">{data.text}</pre>
      </details>

      <button className="btn btn--primary" type="submit">
        Find savings →
      </button>
    </form>
  );
}

function LineTable({ items, matches }: { items: LineItem[]; matches?: Match[] }) {
  return (
    <table className="rates lines__table">
      <thead>
        <tr>
          <th>#</th>
          <th>Charge</th>
          <th className="num">Billed</th>
          {matches && <th className="num">Posted cash</th>}
        </tr>
      </thead>
      <tbody>
        {items.map((it, i) => {
          const m = matches?.[i];
          const high = m?.hospital_cash != null && it.charge != null && it.charge > m.hospital_cash * (m.quantity || 1) * 1.02;
          return (
            <tr key={i}>
              <td className="muted">{i}</td>
              <td>
                {it.description}
                <div className="code">
                  {[it.service_date, m?.code ? `${m.code_type} ${m.code}` : it.code, m?.match_method === "vector" ? `matched ${Math.round((m.match_score ?? 0) * 100)}%` : null]
                    .filter(Boolean)
                    .join(" · ")}
                </div>
              </td>
              <td className={`num ${high ? "over" : ""}`}>{money(it.charge)}</td>
              {matches && <td className="num">{money(m?.hospital_cash != null ? m.hospital_cash * (m.quantity || 1) : null)}</td>}
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}

function Results({ data, result }: { data: ExtractResponse; result: AnalyzeResponse }) {
  const a = result.analysis;
  const sources = useMemo(() => new Map(result.knowledge.map((k) => [k.id, k])), [result.knowledge]);
  const [copied, setCopied] = useState(false);
  const due = a.amount_due ?? data.bill.amount_due;

  return (
    <div className="results">
      <div className="savings">
        <div className="savings__label">Possible savings</div>
        <div className="savings__value">{range(a.total_savings_low, a.total_savings_high)}</div>
        {due != null && <div className="savings__of">off {money(due)} due</div>}
        {due != null && due > 0 && (
          <div className="savings__bar" aria-hidden="true">
            <span style={{ width: `${Math.min(100, (a.total_savings_high / due) * 100)}%` }} />
            <span style={{ width: `${Math.min(100, (a.total_savings_low / due) * 100)}%` }} />
          </div>
        )}
      </div>
      <p className="lede-sm">{a.summary}</p>

      {a.plan?.length > 0 && (
        <>
          <h3>Your next steps</h3>
          <ol className="plan">
            {a.plan.map((step, i) => (
              <li key={i}>{step}</li>
            ))}
          </ol>
        </>
      )}
      {!result.rag_ready && (
        <p className="notice">The savings knowledge base isn&rsquo;t built on this server yet, so legal protections may be missing.</p>
      )}

      <h3>Opportunities ({a.opportunities.length})</h3>
      <ol className="opps">
        {a.opportunities.map((o, i) => (
          <li key={i} className={`opp opp--${o.confidence}`} style={{ "--i": i } as React.CSSProperties}>
            <div className="opp__top">
              <span className="tag-pill">{CATEGORY_LABEL[o.category] ?? o.category}</span>
              <span className="opp__save">
                {o.estimated_savings_high > 0 ? range(o.estimated_savings_low, o.estimated_savings_high) : ""}
              </span>
            </div>
            <h4>{o.title}</h4>
            <p>{o.explanation}</p>
            {o.line_indexes.length > 0 && (
              <p className="muted small">
                Lines: {o.line_indexes.map((n) => data.bill.line_items[n]?.description ?? `#${n}`).join(", ")}
              </p>
            )}
            <ol className="opp__steps">
              {o.next_steps.map((s, n) => (
                <li key={n}>{s}</li>
              ))}
            </ol>
            <div className="opp__meta">
              <span className={`conf conf--${o.confidence}`}>{o.confidence} confidence</span>
              {o.knowledge_ids.map((id) => {
                const k = sources.get(id);
                return k ? (
                  <a key={id} href={k.source_url ?? undefined} target="_blank" rel="noreferrer" title={k.text}>
                    {k.title.split(":")[0]}
                  </a>
                ) : null;
              })}
            </div>
          </li>
        ))}
      </ol>

      {a.questions_to_ask.length > 0 && (
        <>
          <h3>Questions to ask the billing office</h3>
          <ul className="qs">
            {a.questions_to_ask.map((q, i) => (
              <li key={i}>{q}</li>
            ))}
          </ul>
        </>
      )}

      <h3>Dispute letter</h3>
      <div className="letter">
        <button
          className="btn btn--small"
          onClick={() => {
            navigator.clipboard.writeText(a.dispute_letter);
            setCopied(true);
            setTimeout(() => setCopied(false), 1500);
          }}
        >
          {copied ? "Copied" : "Copy"}
        </button>
        <pre>{a.dispute_letter}</pre>
      </div>

      <details className="lines" open>
        <summary>Your bill vs. the hospital&rsquo;s posted prices</summary>
        <LineTable items={data.bill.line_items} matches={result.matches} />
      </details>

      {a.caveats.length > 0 && (
        <ul className="caveats">
          {a.caveats.map((c, i) => (
            <li key={i}>{c}</li>
          ))}
        </ul>
      )}
      <p className="disclaimer">{result.disclaimer}</p>
    </div>
  );
}

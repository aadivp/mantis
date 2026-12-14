"use client";

// Mantis home screen. Two tools:
// A. Check my bill: upload a bill, a panel slides in and walks through the analysis
//    (see components/BillFlow.tsx).
// B. Compare prices:
//    1. Search a procedure ("knee mri")        -> GET /procedures?q=...
//    2. Pick one: a panel slides in            -> GET /prices?code=...
//    3. Pick a hospital: a second panel slides -> GET /prices/{hospital_id}?code=...

import { useEffect, useMemo, useRef, useState } from "react";
import Heatwave from "./components/Heatwave";
import Logo from "./components/Logo";
import BillFlow from "./components/BillFlow";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

// Dark edge -> bright crown, all in the site's green.
const HEAT_COLORS = ["#166534", "#22c55e", "#86efac", "#d9ffd9"];

type Procedure = { code: string; code_type: string; name: string; category: string };

type HospitalPrice = {
  hospital_id: string;
  hospital_name: string | null;
  display_name: string | null;
  city: string | null;
  state: string | null;
  last_updated_on: string | null;
  gross_charge: number | null;
  cash_price: number | null;
  negotiated_min: number | null;
  negotiated_median: number | null;
  negotiated_max: number | null;
  plans_with_rates: number;
};

type PricesResponse = {
  summary: {
    hospitals: number;
    cash_min: number | null;
    cash_max: number | null;
    negotiated_min: number | null;
    negotiated_median: number | null;
    negotiated_max: number | null;
  } | null;
  hospitals: HospitalPrice[];
  disclaimer: string;
};

type Rate = {
  payer_name: string;
  plan_name: string | null;
  setting: string | null;
  negotiated_dollar: number | null;
  negotiated_percentage: number | null;
  negotiated_algorithm: string | null;
  estimated_amount: number | null;
  methodology: string | null;
};

type SortKey = "cash" | "insurer";
type StateFilter = "ALL" | "DC" | "MD" | "VA";

const QUICK_PICKS = ["knee MRI", "colonoscopy", "CT abdomen", "blood panel", "knee replacement"];

const money = (n: number | null | undefined) =>
  n == null
    ? "—"
    : n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });

// Price files write dates as "2026-04-01" or "4/1/2026"; show both as "Apr 1, 2026".
const date = (s: string | null) => {
  if (!s) return "unknown";
  const us = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{4})$/);
  const d = us ? new Date(+us[3], +us[1] - 1, +us[2]) : new Date(`${s}T00:00:00`);
  return isNaN(d.getTime())
    ? s
    : d.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
};

const title = (s: string) => s.replace(/\b\w/g, (c) => c.toUpperCase());

export default function Home() {
  const [query, setQuery] = useState("");
  const [focused, setFocused] = useState(false);
  const [matches, setMatches] = useState<Procedure[]>([]);
  const [selected, setSelected] = useState<Procedure | null>(null);
  const [prices, setPrices] = useState<PricesResponse | null>(null);
  const [hospital, setHospital] = useState<HospitalPrice | null>(null);
  const [error, setError] = useState<string | null>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const [mode, setMode] = useState<"bill" | "price">("bill");
  const [billFile, setBillFile] = useState<File | null>(null);

  // Search procedures as the user types (debounced so we don't fire on every keystroke).
  useEffect(() => {
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const res = await fetch(`${API}/procedures?q=${encodeURIComponent(query)}`, {
          signal: controller.signal,
        });
        if (!res.ok) throw new Error(`API error ${res.status}`);
        setMatches(await res.json());
        setError(null);
      } catch (e) {
        if ((e as Error).name !== "AbortError") setError("Can't reach the Mantis API. Is it running?");
      }
    }, 150);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  // Escape closes the top-most panel.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      if (billFile) setBillFile(null);
      else if (hospital) setHospital(null);
      else if (selected) setSelected(null);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [billFile, hospital, selected]);

  async function choose(p: Procedure) {
    setFocused(false);
    inputRef.current?.blur();
    setSelected(p);
    setHospital(null);
    setPrices(null);
    try {
      const res = await fetch(
        `${API}/prices?code=${encodeURIComponent(p.code)}&code_type=${encodeURIComponent(p.code_type)}`,
      );
      if (!res.ok) throw new Error(`API error ${res.status}`);
      setPrices(await res.json());
    } catch {
      setError("Couldn't load prices.");
    }
  }

  const open = selected !== null;
  const billOpen = billFile !== null;
  const showResults = focused && matches.length > 0;

  return (
    <div className={`app ${open || billOpen ? "app--panel-open" : ""}`}>
      <section className="hero">
        <div className="hero__bg" aria-hidden="true">
          <Heatwave
            colors={HEAT_COLORS}
            source="bottom"
            spacing={1.1}
            spread={1.4}
            heat={1}
            opacity={0.6}
            haze={0.4}
            grain={0.1}
            fade={0.15}
            speed={0.6}
            mouseInteraction
            clickWave
          />
        </div>

        <header className="nav">
          <span className="brand">
            <Logo size={24} />
            mantis
          </span>
          <span className="nav__meta">For DMV residents, by DMV residents</span>
        </header>

        <div className="hero__body">
          <p className="eyebrow">Hospital bill checker for DC, Maryland &amp; Virginia</p>
          <h1>
            Upload your bill.
            <br />
            <span className="accent">Find what you don&rsquo;t owe.</span>
          </h1>
          <p className="lede">
            Mantis reads your hospital bill, checks every line against the prices the hospital is
            required to publish, and finds errors, protections and assistance you qualify for.
          </p>

          <div className="tabs" role="tablist">
            <button role="tab" aria-selected={mode === "bill"} className={mode === "bill" ? "on" : ""} onClick={() => setMode("bill")}>
              Check my bill
            </button>
            <button role="tab" aria-selected={mode === "price"} className={mode === "price" ? "on" : ""} onClick={() => setMode("price")}>
              Compare prices
            </button>
          </div>

          {mode === "bill" && <Dropzone onFile={setBillFile} />}

          {mode === "price" && (
          <>
          <div className={`search ${showResults ? "search--open" : ""}`}>
            <svg className="search__icon" viewBox="0 0 24 24" aria-hidden="true">
              <circle cx="11" cy="11" r="7" />
              <path d="m20 20-3.5-3.5" />
            </svg>
            <input
              ref={inputRef}
              placeholder="Search a procedure or billing code"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onFocus={() => setFocused(true)}
              onBlur={() => setTimeout(() => setFocused(false), 120)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && matches[0]) choose(matches[0]);
              }}
              autoComplete="off"
              aria-label="Search a procedure or billing code"
            />
            {showResults && (
              <ul className="search__results" role="listbox">
                {matches.slice(0, 7).map((p) => (
                  <li key={`${p.code_type}-${p.code}`}>
                    <button onMouseDown={(e) => e.preventDefault()} onClick={() => choose(p)}>
                      <span className="result__name">{p.name}</span>
                      <span className="result__meta">
                        {p.category} · {p.code_type} {p.code}
                      </span>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {error && <p className="error">{error}</p>}

          <div className="chips">
            {QUICK_PICKS.map((q) => (
              <button
                key={q}
                className="chip"
                onClick={() => {
                  setQuery(q);
                  setFocused(true);
                  inputRef.current?.focus();
                }}
              >
                {q}
              </button>
            ))}
          </div>
          </>
          )}
        </div>

        <dl className="facts">
          <div>
            <dt>Hospitals</dt>
            <dd>21</dd>
          </div>
          <div>
            <dt>Prices indexed</dt>
            <dd>33.3M</dd>
          </div>
          <div>
            <dt>Same knee MRI</dt>
            <dd>$278 – $3,077</dd>
          </div>
        </dl>
      </section>

      <div
        className={`scrim ${open || billOpen ? "scrim--on" : ""}`}
        onClick={() => {
          setSelected(null);
          setBillFile(null);
        }}
      />

      <aside className={`panel panel--wide ${billOpen ? "panel--open" : ""}`} aria-hidden={!billOpen}>
        <div className="panel__page panel__page--solo">
          {billFile && <BillFlow key={`${billFile.name}-${billFile.lastModified}`} file={billFile} onClose={() => setBillFile(null)} />}
        </div>
      </aside>

      <aside className={`panel ${open ? "panel--open" : ""}`} aria-hidden={!open}>
        <div className={`panel__track ${hospital ? "panel__track--detail" : ""}`}>
          <div className="panel__page">
            {selected && (
              <ComparePage
                procedure={selected}
                prices={prices}
                onClose={() => setSelected(null)}
                onPick={setHospital}
              />
            )}
          </div>
          <div className="panel__page">
            {selected && hospital && (
              <HospitalPage procedure={selected} hospital={hospital} onBack={() => setHospital(null)} />
            )}
          </div>
        </div>
      </aside>
    </div>
  );
}

const ACCEPT = "application/pdf,image/png,image/jpeg,image/webp";

function Dropzone({ onFile }: { onFile: (f: File) => void }) {
  const [over, setOver] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const take = (f: File | undefined) => {
    if (!f) return;
    if (!ACCEPT.split(",").includes(f.type)) return setProblem("Upload a PDF or a photo (PNG, JPEG, WEBP).");
    if (f.size > 20 * 1024 * 1024) return setProblem("That file is over 20 MB.");
    setProblem(null);
    onFile(f);
  };
  return (
    <>
      <label
        className={`drop ${over ? "drop--over" : ""}`}
        onDragOver={(e) => {
          e.preventDefault();
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(e) => {
          e.preventDefault();
          setOver(false);
          take(e.dataTransfer.files[0]);
        }}
      >
        <input
          type="file"
          accept={ACCEPT}
          onChange={(e) => {
            take(e.target.files?.[0]);
            e.target.value = "";
          }}
        />
        <svg viewBox="0 0 24 24" aria-hidden="true">
          <path d="M12 16V4m0 0-4 4m4-4 4 4" />
          <path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" />
        </svg>
        <span className="drop__title">Drop your hospital bill here, or click to upload</span>
        <span className="drop__sub">PDF or photo · itemized bills work best · nothing is stored</span>
      </label>
      {problem && <p className="error">{problem}</p>}
    </>
  );
}

function ComparePage({
  procedure,
  prices,
  onClose,
  onPick,
}: {
  procedure: Procedure;
  prices: PricesResponse | null;
  onClose: () => void;
  onPick: (h: HospitalPrice) => void;
}) {
  const [sort, setSort] = useState<SortKey>("cash");
  const [state, setState] = useState<StateFilter>("ALL");

  const rows = useMemo(() => {
    const list = (prices?.hospitals ?? []).filter((h) => state === "ALL" || h.state === state);
    const key = (h: HospitalPrice) => (sort === "cash" ? h.cash_price : h.negotiated_median);
    return [...list].sort((a, b) => (key(a) ?? Infinity) - (key(b) ?? Infinity));
  }, [prices, sort, state]);

  const max = Math.max(1, ...rows.map((h) => (sort === "cash" ? h.cash_price : h.negotiated_median) ?? 0));
  const s = prices?.summary;

  return (
    <>
      <div className="panel__head">
        <div>
          <p className="eyebrow">
            {procedure.category} · {procedure.code_type} {procedure.code}
          </p>
          <h2>{procedure.name}</h2>
        </div>
        <button className="icon-btn" onClick={onClose} aria-label="Close">
          ✕
        </button>
      </div>

      {!prices && <Skeleton />}
      {prices && !s && <p className="muted">No hospitals in this area list a price for this yet.</p>}

      {s && (
        <>
          <div className="stats">
            <Stat label="Lowest cash" value={money(s.cash_min)} highlight />
            <Stat label="Median insurer" value={money(s.negotiated_median)} />
            <Stat label="Hospitals" value={String(s.hospitals)} />
          </div>

          <div className="toolbar">
            <div className="segmented" role="tablist">
              {(["cash", "insurer"] as SortKey[]).map((k) => (
                <button key={k} className={sort === k ? "on" : ""} onClick={() => setSort(k)}>
                  {k === "cash" ? "Cash price" : "Insurer median"}
                </button>
              ))}
            </div>
            <div className="segmented">
              {(["ALL", "DC", "MD", "VA"] as StateFilter[]).map((k) => (
                <button key={k} className={state === k ? "on" : ""} onClick={() => setState(k)}>
                  {k === "ALL" ? "All" : k}
                </button>
              ))}
            </div>
          </div>

          <ol className="rank">
            {rows.map((h, i) => {
              const value = sort === "cash" ? h.cash_price : h.negotiated_median;
              return (
                <li key={h.hospital_id} style={{ "--i": i } as React.CSSProperties}>
                  <button className="rank__row" onClick={() => onPick(h)}>
                    <span className="rank__n">{String(i + 1).padStart(2, "0")}</span>
                    <span className="rank__body">
                      <span className="rank__top">
                        <span className="rank__name">{h.display_name ?? h.hospital_id}</span>
                        <span className="rank__price">{money(value)}</span>
                      </span>
                      <span className="rank__bar">
                        <span style={{ width: `${value ? Math.max(3, (value / max) * 100) : 0}%` }} />
                      </span>
                      <span className="rank__meta">
                        {[h.city, h.state].filter(Boolean).join(", ")}
                        {sort === "cash"
                          ? h.negotiated_median != null && ` · insurer median ${money(h.negotiated_median)}`
                          : h.cash_price != null && ` · cash ${money(h.cash_price)}`}
                        {h.negotiated_median == null && h.state === "MD" && " · state-set rate"}
                      </span>
                    </span>
                    <span className="rank__go" aria-hidden="true">
                      →
                    </span>
                  </button>
                </li>
              );
            })}
          </ol>

          <p className="disclaimer">{prices?.disclaimer}</p>
        </>
      )}
    </>
  );
}

function HospitalPage({
  procedure,
  hospital,
  onBack,
}: {
  procedure: Procedure;
  hospital: HospitalPrice;
  onBack: () => void;
}) {
  const [rates, setRates] = useState<Rate[] | null>(null);

  useEffect(() => {
    let live = true;
    setRates(null);
    fetch(
      `${API}/prices/${encodeURIComponent(hospital.hospital_id)}?code=${encodeURIComponent(procedure.code)}` +
        `&code_type=${encodeURIComponent(procedure.code_type)}`,
    )
      .then((r) => r.json())
      .then((d) => live && setRates(d.rates ?? []))
      .catch(() => live && setRates([]));
    return () => {
      live = false;
    };
  }, [hospital, procedure]);

  // One row per payer + plan: the lowest standard rate it lists.
  const plans = useMemo(() => {
    const best = new Map<string, Rate>();
    for (const r of rates ?? []) {
      if (r.negotiated_dollar == null) continue;
      const k = `${r.payer_name}|${r.plan_name ?? ""}`;
      const prev = best.get(k);
      if (!prev || r.negotiated_dollar < (prev.negotiated_dollar ?? Infinity)) best.set(k, r);
    }
    return [...best.values()].sort((a, b) => (a.negotiated_dollar ?? 0) - (b.negotiated_dollar ?? 0));
  }, [rates]);

  return (
    <>
      <div className="panel__head">
        <button className="back" onClick={onBack}>
          ← All hospitals
        </button>
      </div>
      <p className="eyebrow">{[hospital.city, hospital.state].filter(Boolean).join(", ")}</p>
      <h2>{hospital.display_name ?? hospital.hospital_id}</h2>
      <p className="muted small">
        {procedure.name} · file updated {date(hospital.last_updated_on)}
      </p>

      <div className="stats">
        <Stat label="Cash price" value={money(hospital.cash_price)} highlight />
        <Stat label="List price" value={money(hospital.gross_charge)} />
        <Stat label="Insurer plans" value={String(hospital.plans_with_rates)} />
      </div>

      <h3>What each insurer pays</h3>
      {!rates && <Skeleton />}
      {rates && plans.length === 0 && (
        <p className="muted">
          {hospital.state === "MD"
            ? "Maryland sets one rate for every insurer, so this hospital doesn't list rates by plan."
            : "This hospital doesn't list insurer rates for this procedure."}
        </p>
      )}
      {plans.length > 0 && (
        <table className="rates">
          <thead>
            <tr>
              <th>Insurer</th>
              <th>Plan</th>
              <th className="num">Rate</th>
            </tr>
          </thead>
          <tbody>
            {plans.map((r) => {
              const cheaper = hospital.cash_price != null && (r.negotiated_dollar ?? 0) > hospital.cash_price;
              return (
                <tr key={`${r.payer_name}|${r.plan_name}`}>
                  <td>{title(r.payer_name)}</td>
                  <td className="muted">{r.plan_name ? title(r.plan_name) : "—"}</td>
                  <td className="num">
                    {money(r.negotiated_dollar)}
                    {cheaper && <span className="tag">cash is cheaper</span>}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </>
  );
}

function Stat({ label, value, highlight }: { label: string; value: string; highlight?: boolean }) {
  return (
    <div className={`stat ${highlight ? "stat--hi" : ""}`}>
      <div className="stat__label">{label}</div>
      <div className="stat__value">{value}</div>
    </div>
  );
}

function Skeleton() {
  return (
    <div className="skeleton" aria-label="Loading">
      <span />
      <span />
      <span />
    </div>
  );
}

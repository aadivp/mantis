"use client";

// The whole v1 site is this one page:
// 1. type a procedure ("knee mri") -> GET /procedures?q=...
// 2. pick one                       -> GET /prices?code=...
// 3. see every hospital's prices side by side.

import { useEffect, useState } from "react";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

type Procedure = { code: string; code_type: string; name: string; category: string };

type HospitalPrice = {
  hospital_id: string;
  hospital_name: string | null;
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
    negotiated_min: number | null;
    negotiated_median: number | null;
    negotiated_max: number | null;
  } | null;
  hospitals: HospitalPrice[];
  disclaimer: string;
};

const money = (n: number | null | undefined) =>
  n == null ? "—" : n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });

export default function Home() {
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<Procedure[]>([]);
  const [selected, setSelected] = useState<Procedure | null>(null);
  const [prices, setPrices] = useState<PricesResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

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
    }, 200);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [query]);

  async function choose(p: Procedure) {
    setSelected(p);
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

  return (
    <main>
      <h1>Mantis</h1>
      <p className="sub">What hospitals near you actually charge, from their own public price files.</p>

      <label htmlFor="q" className="sub">Search a procedure or billing code</label>
      <input
        id="q"
        placeholder="e.g. knee MRI, colonoscopy, 80053"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        autoComplete="off"
      />
      {error && <p className="error">{error}</p>}

      {matches.length > 0 && (
        <ul className="results">
          {matches.slice(0, 8).map((p) => (
            <li key={`${p.code_type}-${p.code}`}>
              <button onClick={() => choose(p)}>
                <span>{p.name}</span>
                <span className="code">{p.code_type} {p.code}</span>
              </button>
            </li>
          ))}
        </ul>
      )}

      {selected && (
        <section>
          <h2>{selected.name}</h2>
          {!prices && <p className="sub">Loading…</p>}
          {prices && !prices.summary && <p className="sub">No hospitals in this area list a price for this yet.</p>}
          {prices?.summary && (
            <>
              <div className="stats">
                <Stat label="Hospitals" value={String(prices.summary.hospitals)} />
                <Stat label="Lowest cash price" value={money(prices.summary.cash_min)} />
                <Stat label="Lowest insurer rate" value={money(prices.summary.negotiated_min)} />
                <Stat label="Median insurer rate" value={money(prices.summary.negotiated_median)} />
                <Stat label="Highest insurer rate" value={money(prices.summary.negotiated_max)} />
              </div>
              <table>
                <thead>
                  <tr>
                    <th>Hospital</th>
                    <th className="num">Cash price</th>
                    <th className="num">Insurer rates (low – median – high)</th>
                    <th className="num">Plans</th>
                    <th className="num">List price</th>
                  </tr>
                </thead>
                <tbody>
                  {prices.hospitals.map((h) => (
                    <tr key={h.hospital_id}>
                      <td>
                        {h.hospital_name ?? h.hospital_id}
                        <div className="code">updated {h.last_updated_on ?? "unknown"}</div>
                      </td>
                      <td className="num">{money(h.cash_price)}</td>
                      <td className="num">
                        {money(h.negotiated_min)} – {money(h.negotiated_median)} – {money(h.negotiated_max)}
                      </td>
                      <td className="num">{h.plans_with_rates}</td>
                      <td className="num">{money(h.gross_charge)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
              <p className="disclaimer">{prices.disclaimer}</p>
            </>
          )}
        </section>
      )}
    </main>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div className="stat">
      <div className="label">{label}</div>
      <div className="value">{value}</div>
    </div>
  );
}

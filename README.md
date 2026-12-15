<p align="center">
  <img src="docs/images/banner.svg" alt="Mantis: upload your hospital bill, find what you don't owe" width="100%">
</p>

**Mantis checks hospital bills for patients in DC, Maryland and Virginia.** Upload a bill as a PDF or a photo. Mantis compares every charge with the prices the hospital is legally required to publish. It flags errors and finds the protections and financial assistance you qualify for. Then it gives you a short, ordered list of what to do next, plus a dispute letter ready to send.

## What it finds

- **Billing errors**: duplicate charges, room charges on the day you went home, lines above the hospital's own list price
- **Overcharges**: anything above the hospital's posted cash price (if you're uninsured) or your insurer's negotiated rate
- **Legal protections**: No Surprises Act, Good Faith Estimate disputes, Maryland, DC and Virginia rules
- **Financial assistance**: free or discounted care based on your household income (nonprofit hospitals must offer it)
- **Payment terms**: interest-free payment plans, collections protections, how to negotiate

## How to use it

1. **Get your itemized bill.** Download it from the hospital's patient portal, or call billing and ask for an itemized statement (it's free). A summary bill works, but an itemized one lets Mantis check every line.
2. **Upload it** on the home page. PDFs and phone photos both work, up to 20 MB.
3. **Check the details.** Mantis shows the hospital, the amount you owe and every line it read. Fix anything it got wrong, then pick your coverage. Add your household size and income if you want it to check financial assistance.
4. **Get your plan.** You'll see how much you could save, your next steps in order, each issue it found with sources, questions to ask the billing office, and a dispute letter you can copy.

Want to try it without a real bill? Use the fake ones in [`samples/bills/`](samples/bills/): a PDF and a phone photo of the same ER visit.

The **Compare prices** tab lets you look up what 21 DMV hospitals charge for common procedures before you go.

## How it works

| Step | What happens | Built with |
|---|---|---|
| **Read** | Text is pulled from the PDF, or from the photo with OCR. ID numbers are removed. | pypdfium2, Tesseract |
| **Parse** | Rules pick out each charge: date, billing code, description, amount, and the totals. | Python regex |
| **Match** | Each line is matched to a billing code, using vector search when none is printed. It's then priced against the hospital's own published rates. | pgvector, DuckDB over 33M prices |
| **Check** | Plain rules flag duplicates, overcharges, Good Faith Estimate overruns and assistance eligibility. | Python |
| **Plan** | The most relevant sections of a sourced savings knowledge base are retrieved (RAG). An LLM turns everything into next steps, citing those sources. | pgvector, Anthropic API |

Only the last step uses an LLM. Bills are processed in memory and never stored. Read [`docs/GUIDE.md`](docs/GUIDE.md) for a tour of every part.

## Run it locally

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) and an API key from [console.anthropic.com](https://console.anthropic.com).

```bash
git clone https://github.com/aadivp/mantis.git
cd mantis
cp .env.example .env        # then paste your key after ANTHROPIC_API_KEY=
make up                     # builds everything, downloads hospital prices, builds the vector index
```

Open http://localhost:3000. The first `make up` downloads all 21 hospitals' price files (a few GB), so give it a while; later runs are quick.

<details>
<summary>Developing without Docker</summary>

```bash
make setup      # Python virtualenv + web dependencies
make ingest     # download and normalize hospital prices into ./data
make index      # build the pgvector index (needs Postgres: docker compose up -d postgres)
make api        # API on :8000 with auto-reload
make web        # website on :3000 with hot reload
make test       # backend tests
```

Reading photos needs Tesseract on your machine (`brew install tesseract`). PDFs work without it.
</details>

## Design

<p align="center">
  <img src="docs/images/design-theme.svg" alt="Mantis design theme: black and green palette, Geist Sans and Geist Mono, and the main UI components" width="100%">
</p>

Dark only, near-black with one mint green accent. Geist Sans for words, Geist Mono for numbers and codes. The logo is a 9×7 pixel mantis head, used as the favicon too.

## Stack

FastAPI · Next.js 16 / React 19 · DuckDB + Parquet · Postgres 16 + pgvector · fastembed (local embeddings) · Tesseract OCR · Anthropic API · Docker Compose · GitHub Actions CI

---

<sub>Mantis is an informational tool, not legal, medical or financial advice. Prices come from hospitals' public price transparency files and may be out of date.</sub>

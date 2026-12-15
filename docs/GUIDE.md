# Mantis: every part explained

This guide walks through the system in the order data flows through it, then
lists what to learn and in what order.

---

## 1. The data: hospital price transparency files

Since 2021, a federal rule (CMS Hospital Price Transparency) requires every US
hospital to publish a **machine-readable file (MRF)** listing, for every item
and service:

- **Gross charge**: the "list price". Almost nobody pays it.
- **Discounted cash price**: what you pay without insurance.
- **Negotiated rates**: what each insurer (payer) and plan agreed to pay.
- **Min / max** negotiated rate across all payers.

Since 2024, files must follow a CMS template (JSON, CSV "tall", or CSV "wide"),
and each hospital must host **`cms-hpt.txt`** at the root of its website pointing
to the file. Hospitals still interpret the template differently, which is why
normalization and quality checks matter.

**Billing codes** identify what was done:
- **CPT / HCPCS**: individual services (73721 = an MRI of a leg joint).
- **MS-DRG**: a whole inpatient stay (470 = hip/knee replacement stay).
- **CDM**: the hospital's own internal code. Not comparable across hospitals.

CPT code *descriptions* are copyrighted by the AMA, so Mantis uses its own plain-language names.

---

## 2. Config (`config/`)

- **`hospitals.yaml`**: which hospitals to ingest. Each has an `id`, a `name`, and
  either a `website` (Mantis reads `<website>/cms-hpt.txt`) or a direct `mrf_url`.
- **`procedures.yaml`**: the procedures people can search, with Mantis's own names.

Keeping these in config files rather than code means adding a hospital is a
one-line change that goes through CI like any other change.

---

## 3. Ingestion pipeline (`backend/mantis/ingest/`)

Run with `mantis-ingest run`. For each hospital:

| Step | File | What happens | Concept to understand |
|---|---|---|---|
| Discover | `discover.py` | Fetch `cms-hpt.txt`, find the `mrf-url` | HTTP, parsing a simple text format |
| Download | `download.py` | Stream the file to disk in 1 MB chunks; unwrap .zip/.gz; write to a temp file and rename | **Streaming I/O**, atomic writes |
| Parse | `parse_json.py`, `parse_csv.py` | Walk the file one record at a time and convert each into a `PriceRow` | **Streaming parsers** (files can be 10+ GB, bigger than RAM) |
| Check | `quality.py` | Count missing codes, negative or absurd prices, stale files while rows stream past | **Data validation** |
| Write | `writer.py` | Write rows to Parquet in batches of 50,000 | **Columnar storage**, batching |
| Orchestrate | `pipeline.py`, `cli.py` | Run every hospital; one failure never stops the others; non-zero exit if any failed | Error isolation, exit codes for automation |

### The key idea: normalization (`models.py`)

Three input formats, one output shape. Every parser produces `PriceRow`
objects with the same fields, so nothing downstream cares which format a
hospital used. Adding a new format means writing one parser, nothing else.

### Why streaming matters

`json.load()` on a 20 GB file needs 20+ GB of RAM and crashes. `ijson` walks
the file event by event (start of object, a key, a value...) so memory stays
flat no matter the file size. The CSV parser does the same with Python's `csv`
reader, and the Parquet writer flushes every 50,000 rows.

---

## 4. Storage: two databases, two jobs

### Parquet + DuckDB (the price data)
- **Parquet** is a columnar file format: each column is stored and compressed
  separately. A query that reads `negotiated_dollar` for one code skips every
  other column. Typically 5–20× smaller than the original JSON.
- **DuckDB** is an in-process analytical SQL engine. No server: the API opens
  `data/prices/*.parquet` and runs SQL over it directly. It's built for scans and
  aggregations (`median`, `GROUP BY`) over millions of rows.
- See `backend/mantis/api/store.py` for the queries.

### Postgres (operational data)
Schema in `db/migrations/001_init.sql`:
- `hospitals`: the registry.
- `ingest_runs`: one row per hospital per refresh, so you have a history of what ran and how it went.
- `quality_issues`: what each run's checks found.
- `procedures`: the search catalog, with a **full-text search** column (`tsvector`)
  and an `embedding` column reserved for semantic search (pgvector) in v2.

**Why both?** Postgres is great at many small reads and writes with constraints
and transactions (OLTP). DuckDB is great at scanning huge tables to compute
aggregates (OLAP). Real data systems usually have both, and explaining this
trade-off is a strong interview answer.

---

## 5. API (`backend/mantis/api/`)

FastAPI app. Interactive docs at `http://localhost:8000/docs`.

| Endpoint | Returns |
|---|---|
| `GET /health` | Status and how many hospitals have data (for uptime checks) |
| `GET /hospitals` | Hospitals with data loaded |
| `GET /procedures?q=knee` | Matching procedures (Postgres full-text search, or the YAML file if no database) |
| `GET /prices?code=73721` | One row per hospital: cash price and low/median/high insurer rates, plus an overall summary |
| `GET /prices/{hospital_id}?code=73721` | Every payer/plan rate one hospital lists |

Concepts: REST design, query parameters, **parameterized SQL** (never paste user
input into SQL strings; see `$code` placeholders), CORS (which websites may call
the API), and the app-factory pattern (`create_app(settings)`) that makes testing easy.

---

## 6. Website (`web/`)

Next.js (React) with one page, `web/app/page.tsx`:
1. Typing calls `/procedures` (debounced 200 ms so it doesn't fire on every keystroke).
2. Clicking a result calls `/prices`.
3. A summary row and a comparison table render, with a disclaimer.

Concepts: React state (`useState`), effects (`useEffect`), fetching data,
`NEXT_PUBLIC_*` env vars (baked into the browser bundle at build time).

---

## 7. Docker (`backend/Dockerfile`, `web/Dockerfile`, `docker-compose.yml`)

- **Dockerfile** = a recipe for an image. The backend image installs dependencies
  *before* copying code so Docker can reuse that cached layer when only code changes.
  It also runs as a non-root user.
- The web image is **multi-stage**: build in one stage, copy only the output into
  a small final image.
- **docker-compose.yml** runs four services together: `postgres`, `api`, `web`, and
  `ingest` (a one-off job, started with `docker compose run --rm ingest`).
- **Volumes**: `./data` is shared so the ingest job writes files the API reads;
  `pgdata` keeps the database between restarts.

The same images run in CI and in production, which is the main point of Docker.

---

## 8. CI/CD (`.github/workflows/`)

- **`ci.yml`** runs on every push and pull request:
  1. `backend`: lint (ruff) + tests (pytest). The tests include a full
     end-to-end run: ingest the sample files, then query the API.
  2. `web`: type-check + production build.
  3. `docker`: build both images.
- **`nightly-ingest.yml`** runs every night: re-downloads every hospital's file,
  runs quality checks, and saves the Parquet output. A failing hospital turns
  the run red, so broken data gets noticed.

"CD" (continuous **deployment**, shipping automatically to production after CI
passes) is the next step. See `DEPLOY.md`.

---

## 9. Tests (`backend/tests/`)

| Test | What it proves |
|---|---|
| `test_parsers.py` | All three CMS formats parse into the right rows; messy money strings parse |
| `test_pipeline_and_api.py` | `cms-hpt.txt` parsing; quality checks flag bad data; full pipeline → API returns correct comparisons |

When you hit a weird real-world file, save a tiny slice of it as a new sample
and add a test. Over time this becomes your most valuable asset.

---

## 10. The bill checker: LLM + RAG (`backend/mantis/bills/`, `backend/mantis/rag/`)

A user uploads a hospital bill. The LLM is used for one thing only: turning the evidence into next steps. Everything before that is plain code.

| Step | Code | What happens |
|---|---|---|
| 1. Read | `bills/ocr.py` | Turn the file into text. PDFs from a patient portal have a text layer, read with pypdfium2. Photos and scans go through **Tesseract**, an open-source OCR engine. No LLM. |
| 2. Parse | `bills/parse.py` | Regex rules pull out each charge row (date, revenue code, CPT/HCPCS code, description, quantity, amounts) and the totals, amount due, insurer and self-pay status. `redact()` strips SSNs, birth dates, member IDs and account numbers (keeping the last 4) before the text goes anywhere. The user can check the amount and the text before continuing. |
| 3. Match | `bills/match.py` | The hospital is found by comparing the bill's first lines with the 21 known hospitals. Each line gets a billing code: printed on the bill, the same wording in the hospital's own price file, or **vector search** over ~63K code descriptions ("HC CBC W/DIFF" → CPT 85025). DuckDB then looks up that hospital's posted list, cash and insurer prices. |
| 4. Check | `bills/checks.py` | Plain-Python rules: duplicates, charges above the hospital's own list or cash price, room charged on discharge day, a bill $400+ over the Good Faith Estimate, income-based financial assistance (federal poverty level math). |
| 5. Next steps | `bills/analyze.py` | **RAG + LLM.** The checks and the patient's situation become search queries; pgvector returns the most relevant sections of the savings knowledge base (`config/knowledge/*.md`). The LLM gets the bill text, parsed lines, prices, checks and those excerpts, and returns an ordered plan, savings ranges, questions to ask and a dispute letter, citing excerpts by id. `finalize()` drops citations it wasn't given and caps savings at the amount due. |

**Why not use the LLM to read the bill too?** OCR and regexes are free, fast, deterministic and testable, and the bill's images never leave the server. The rules don't have to be perfect: the LLM also sees the raw text and can fill in lines the parser missed.

**Why rules and an LLM?** Rules find the money exactly; the model explains it, orders the steps and handles messy bills. Retrieval keeps its legal claims grounded in vetted, sourced text instead of its memory.

**The vector database.** Postgres with the pgvector extension (`db/migrations/002_rag.sql`): `code_catalog` and `knowledge_chunks`, each with a 384-number `embedding` column and an HNSW index for fast nearest-neighbour search by cosine distance. Embeddings come from `BAAI/bge-small-en-v1.5`, run locally with fastembed (ONNX), so indexing costs nothing and needs no key. Build it with:

```bash
docker compose run --rm ingest mantis-ingest index
```

**Privacy.** Bills are read in memory on the server. Only the redacted text is sent to the Claude API, and Mantis doesn't store either. A real deployment handling other people's bills would need a privacy policy and a review of HIPAA obligations.

# What to learn, in order

Learn each thing **by changing this project**, not by watching courses first.

### Must know (you'll touch these in week 1)
1. **Python basics + dataclasses + generators** (`yield`). The whole pipeline is
   generators passing rows along. *Exercise:* add a `drug_unit` field to `PriceRow`.
2. **SQL**: `SELECT`, `WHERE`, `GROUP BY`, aggregates, `JOIN`, `ORDER BY`.
   *Exercise:* add an endpoint for "cheapest hospital for each payer" in `store.py`.
3. **Git + GitHub**: branches, commits, pull requests. CI runs on your PRs.
4. **HTTP/REST**: what a request, a status code and JSON are. Play with `/docs`.

### Should know (weeks 2–4)
5. **Docker**: images vs. containers, Dockerfile layers, volumes, compose.
   *Exercise:* `docker compose up`, then break and fix something.
6. **GitHub Actions**: read `ci.yml` line by line, then add a step.
7. **Postgres specifics**: indexes, `EXPLAIN`, full-text search, migrations.
8. **React + Next.js basics**: components, state, effects. *Exercise:* add a
   page per hospital that uses `/prices/{hospital_id}`.

### Go deeper (where the interesting engineering is)
9. **Columnar storage and DuckDB**: why Parquet is fast, row groups, predicate
   pushdown. Benchmark queries as data grows.
10. **Streaming and large-file processing**: profile memory on a real 5 GB file.
11. **Data quality engineering**: schema drift, anomaly detection, alerting.
12. **RAG (v2)**: embeddings, pgvector, hybrid search, so "scan of my knee" finds 73721.
13. **Deployment and operations**: env vars, secrets, health checks, logs, backups.

### Interview talking points this project gives you
- "Streaming ingestion of multi-GB files in three formats into one normalized schema."
- "Why I used Postgres for operational data and DuckDB/Parquet for analytics."
- "Data-quality gates that keep a broken hospital file from ever reaching users."
- "CI that runs an end-to-end pipeline test on every PR; nightly refresh jobs."
- Real numbers: hospitals covered, rows processed, p95 query latency, users.

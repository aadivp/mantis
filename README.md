# Mantis

**What hospitals actually charge.** US hospitals must publish their prices,
including the rates they negotiated with each insurer, in huge machine-readable
files almost nobody can use. Mantis downloads those files, cleans them up, and
lets anyone search a procedure and compare prices across hospitals.

```
config/hospitals.yaml ──> ingest (discover → download → parse → quality check)
                               │
                               ├──> data/prices/*.parquet ──> DuckDB ──┐
                               └──> Postgres (runs, issues, catalog) ──┤
                                                                       ▼
                                                         FastAPI  ──>  Next.js site
```

> The included hospitals and prices in `samples/` are **synthetic** so the whole
> system runs before you pick a real metro area. See `config/hospitals.yaml`.

## Run it

**Without Docker** (fastest to start):

```bash
make setup     # Python venv + npm install
make ingest    # parse the sample hospitals into ./data
make api       # http://localhost:8000/docs  (interactive API docs)
make web       # http://localhost:3000       (in a second terminal)
```

**With Docker** (the way it runs in production; needs Docker Desktop):

```bash
docker compose up --build -d
docker compose run --rm ingest
```

**Tests:** `make test`

## Layout

| Path | What it is |
|---|---|
| `backend/mantis/ingest/` | The data pipeline: find, download, stream-parse, check, write Parquet |
| `backend/mantis/api/` | FastAPI app serving search and price comparisons |
| `backend/mantis/models.py` | The single normalized row shape every file becomes |
| `backend/tests/` | Parser, quality-check, pipeline and API tests |
| `web/` | Next.js website |
| `config/` | Which hospitals to ingest; the searchable procedure list |
| `db/migrations/` | Postgres schema |
| `samples/` | Synthetic price files in the official CMS formats |
| `.github/workflows/` | CI on every push; nightly data refresh |
| `docs/GUIDE.md` | **Every part explained, and what to learn** |
| `docs/DEPLOY.md` | How to put it on the internet |

Prices shown are what hospitals report. They are not quotes and not medical or billing advice.

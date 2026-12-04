# Deploying Mantis

Not deployed yet. This is the plan for once real hospital data is loaded.

## Recommended setup (cheap, simple)

| Piece | Where | Why |
|---|---|---|
| Website (`web/`) | **Vercel** (free tier) | Made by the Next.js team; connects to GitHub and redeploys on every push |
| API (`backend/`) | **Fly.io** or **Render**, from `backend/Dockerfile` | Runs the same Docker image you test locally; supports a persistent disk |
| Parquet files | A persistent volume on the API machine (later: S3/R2 object storage) | DuckDB reads them directly |
| Postgres | **Neon** or **Supabase** (free tiers include pgvector) | Managed: backups and upgrades handled for you |

Expected cost for one metro area: $0–10/month.

## Steps

1. **Push to GitHub** and confirm CI is green.
2. **Postgres:** create a Neon/Supabase database, run `db/migrations/001_init.sql`
   in its SQL editor, and copy the connection string.
3. **API on Fly.io:**
   ```bash
   cd backend
   fly launch --no-deploy          # creates fly.toml; choose a region near your users
   fly volumes create mantis_data --size 3
   fly secrets set DATABASE_URL="postgresql://..." CORS_ORIGINS="https://your-site.vercel.app"
   ```
   In `fly.toml`, mount the volume at `/data` and set an HTTP health check on `/health`.
   Copy `config/` into the image or mount it, then `fly deploy`.
4. **Load data:** `fly ssh console -C "mantis-ingest run"`, or schedule it.
5. **Website on Vercel:** import the repo, set the root directory to `web`, and set
   `NEXT_PUBLIC_API_URL` to your API's URL.
6. **Continuous deployment:** add a job to `ci.yml` that runs `fly deploy` after
   tests pass on `main` (store `FLY_API_TOKEN` as a GitHub secret). Vercel already
   deploys the site on each push.
7. **Nightly data refresh:** either a Fly scheduled machine running `mantis-ingest run`,
   or extend `nightly-ingest.yml` to upload the Parquet files to the server or to object storage.

## Before you share it publicly
- Real hospitals in `config/hospitals.yaml`; synthetic samples removed from the live config.
- Disclaimer visible on every price page (already in the API and site).
- Show each hospital's `last_updated_on` and a link to its source file.
- Basic monitoring: an uptime check on `/health`, and an alert when the nightly job fails.

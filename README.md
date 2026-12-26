# Document Intelligence System

Upload invoices (PDF, scans, spreadsheets), extract structured fields with evidence, validate them, compare two documents, and search. Next.js UI, Django REST API, Celery worker, PostgreSQL + pgvector.

How to use it: [docs/user-manual.md](docs/user-manual.md). Technology behind every feature: [docs/tech-stack.md](docs/tech-stack.md). Progress and verification status per requirement: [docs/coverage.md](docs/coverage.md). Design: [docs/architecture.md](docs/architecture.md). AI use and prompts: [AI/ai-disclosure.md](AI/ai-disclosure.md). Evaluation: [AI/evaluation/README.md](AI/evaluation/README.md). Scale test: [docs/benchmarks/README.md](docs/benchmarks/README.md).

## Prerequisites
- Docker Desktop (Compose v2), about 6 GB free RAM for the stack, 4 GB disk for images.
- An LLM API key for an OpenAI-compatible endpoint. Free option: a Google AI Studio key (https://aistudio.google.com/apikey).
- Node 20+ only if you want to run the browser tests outside Docker.

## Setup
```bash
cp .env.example .env        # then edit .env
```
Set at least `LLM_API_KEY` and `LLM_MODEL` (a Flash-class model your key can use; `gemini-3.1-flash-lite` worked here). Set `DJANGO_SECRET_KEY` and `POSTGRES_PASSWORD` to your own values (keep `DATABASE_URL` in step). Without a key, uploads still parse and OCR, spreadsheets still work, and PDF/image extraction stops with a clear "LLM not configured" status.

```bash
docker compose up -d --build
```
First start downloads images and the embedding model (a few minutes). Open http://localhost:3000. API docs: http://localhost:8000/api/v1/docs/.

Demo accounts are opt-in: with `SEED_DEMO=1` in `.env` the backend creates `demo` and `other` (the second checks that users cannot see each other's data) using `DEMO_PASSWORD` / `OTHER_PASSWORD`, or random passwords printed in `docker compose logs backend`. The examples below assume `demo` / `demo12345`, which is what the test suite uses locally. Never enable this on a public deployment; use `createsuperuser` instead.

Stop: `docker compose down` (add `-v` to delete the database and stored files).

## Data privacy
Document text is sent to the configured LLM endpoint. Free-tier Gemini may use prompts to improve its products, so use **synthetic or non-sensitive** documents with the default setup. OCR and embeddings run locally. The API key stays on the server (`.env`, git-ignored).

## Try it
Three ready-to-upload demo invoices are in `fixtures/samples/` (synthetic): a clean invoice, one with a deliberately wrong total, and a spreadsheet copy of the first with a different total (for Compare).

More sample files are in `fixtures/files/` (synthetic):
- `acme_inv0042_a.pdf` vs `acme_inv0042_b.pdf`: identical, comparison matches.
- `acme_inv0042_a.pdf` vs `acme_inv0042_excel_mismatch.xlsx`: total 110.00 vs 115.00, a 5.00 difference with both source locations.
- `acme_inv0042_scan_poor.jpg` (OCR), `multi_invoice.pdf` (3 invoices), `bad_total.pdf` (arithmetic error), `missing_tax.pdf` (tax not assumed 0), `sheet_multi.xlsx` / `invoices_semicolon.csv`, and invalid files `corrupt.pdf`, `fake_image.png`, `wrong_ext.pdf`.

UI flow: log in, drop files on Upload and watch per-file progress, open a document to see the page beside editable fields and validation messages, edit and save (audited), then Compare, Search, and Review queue.

## API examples
```bash
B=http://localhost:8000/api/v1
curl -s -c jar $B/auth/me >/dev/null; T=$(grep csrftoken jar | awk '{print $7}')
curl -s -b jar -c jar -H "X-CSRFToken: $T" -H "Content-Type: application/json" \
  -d '{"username":"demo","password":"demo12345"}' $B/auth/login
T=$(grep csrftoken jar | awk '{print $7}')
curl -s -b jar -H "X-CSRFToken: $T" -F files=@fixtures/files/acme_inv0042_a.pdf $B/documents       # 202, per-file result
curl -s -b jar $B/documents/<id>/status                                                            # progress
curl -s -b jar $B/documents/<id>/results                                                           # records, evidence, issues
curl -s -b jar "$B/search?q=INV-0042&mode=hybrid"
curl -s -b jar -H "X-CSRFToken: $T" -H "Content-Type: application/json" \
  -d '{"left_document":"<doc id>","right_document":"<doc id>"}' $B/comparisons
```
`scripts/api.sh` has the same helpers as shell functions. Full route list: the OpenAPI page. Errors use `{"error":{"code","message","details"}}`.

## Tests and evaluation
```bash
# backend (99 tests; needs the stack's db/redis not to be running a heavy job)
docker compose run --rm -T -v "${PWD}/backend:/app" -v "${PWD}/fixtures:/fixtures" -e FIXTURES_DIR=/fixtures backend python -m pytest -v
# browser end-to-end (stack up on :3000; records video)
cd frontend && npm ci && npx playwright install chromium && npx playwright test
# type check / production build
cd frontend && npm run lint && npm run build
# regenerate fixtures / evaluation set (in the backend image, which has the libraries)
docker compose run --rm --no-deps -v "${PWD}:/w" -w /w backend python fixtures/generate.py --out fixtures
docker compose run --rm --no-deps -v "${PWD}:/w" -w /w backend python AI/evaluation/make_dataset.py
# labelled evaluation (live LLM) and 1,000-page benchmark: see AI/evaluation/README.md and docs/benchmarks/README.md
```
Backend tests never contact the LLM provider (the key is blanked in `conftest.py`); extraction tests use a clearly labelled fixture mode. Saved outputs: `docs/test-results/`.

## Configuration
All settings are in `.env.example` with comments: LLM endpoint/model/`LLM_MAX_RPM`, embedding model, limits (`MAX_UPLOAD_MB`, `MAX_PDF_PAGES`, `MAX_IMAGE_PIXELS`), `WORKER_CONCURRENCY`, `SIGNUP_ENABLED` (off by default), `SIGNUP_MAX_PER_HOUR`, `THROTTLE_SIGNUP`, `OCR_DPI`, `OCR_LANG` (default `eng+ben`), `AMOUNT_TOLERANCE`. `EXTRACTION_MODE` (`llm` default; `skip` is only for benchmarks and is reported in warnings).

## Troubleshooting
- **Documents stay `queued`**: the worker is not running or cannot reach Redis. `docker compose logs worker`.
- **"LLM not configured" / extraction partial**: `LLM_API_KEY` or `LLM_MODEL` empty; edit `.env`, then `docker compose up -d backend worker`.
- **429 / slow extraction**: free tier limits. Lower `LLM_MAX_RPM` (calls are spaced, with backoff and Retry-After). Documents retry automatically, or use Retry in the UI.
- **Model 404**: the model name is not available to your key; check the models list in AI Studio.
- **Semantic search returns 503**: the embedding model has not downloaded yet (needs internet on first start); keyword search keeps working.
- **Frontend shows 400 from the API**: add the host to `DJANGO_ALLOWED_HOSTS` (it must include `backend`).
- **Windows**: if `docker` is not found, add `C:\Program Files\Docker\Docker\resources\bin` (or `%LOCALAPPDATA%\Programs\DockerDesktop\resources\bin`) to PATH; WSL2 must be installed.

## Security notes
- Sign-in: CSRF is required; only failed attempts are counted (5 per username and address, 50 per username, per 15 minutes; plus 30 per public address, or 300 per private address, across all usernames). A browser that signed in before gets a signed `known_device` cookie with its own counter, so someone guessing a password cannot lock the real user out of that browser. The coarse per-address cap on sign-in requests (`THROTTLE_LOGIN`, 30/min) is shared by everyone behind the proxy, so known devices are counted in their own per-username bucket instead.
- Client address: the frontend container runs a small edge (`frontend/edge.mjs`) that always replaces any client-sent `X-Forwarded-For` with the real peer address, and the backend port is bound to localhost, so `NUM_PROXIES=1` (the compose default) is trustworthy. On Docker Desktop every local browser arrives from the same private gateway address, so private addresses get a higher but finite cap on failed sign-ins across usernames (`LOGIN_FAILS_PER_SHARED_IP`, 300) while public addresses get the strict one (`LOGIN_FAILS_PER_IP`, 30). Behind your own proxy, add its IP to `EDGE_TRUSTED_PEERS` on the frontend and raise `NUM_PROXIES` by one.
- The backend port is bound to `127.0.0.1`; outside traffic should come through the frontend.
- Demo users: off unless `SEED_DEMO=1`. With it off, demo users that still have an old published default password are disabled at start.
- Upload limits: file size, signature check, PDF page count, rendered-page and per-frame pixel limits (checked before rendering), and a cell/character budget per workbook or CSV.

## Limitations and trade-offs
Synthetic-data evaluation only; single LLM endpoint; invoices (not general documents) are the target schema; English-language OCR; the demo users and session cookies are for local use; no independent security audit. See [docs/architecture.md](docs/architecture.md) for design decisions.

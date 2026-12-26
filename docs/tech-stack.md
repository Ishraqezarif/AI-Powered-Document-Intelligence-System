# Technology by feature

For each feature: what it does, the technologies used, and how they fit together. The user-facing description of each feature is in [user-manual.md](user-manual.md). Component overview, data model and design decisions are in [architecture.md](architecture.md). The authoritative lists are `backend/requirements.txt`, `frontend/package.json`, `docker-compose.yml` and `.env.example`.

## 1. Whole system

| Layer | Technology | Notes |
|---|---|---|
| Frontend | Next.js 15, React 19, TypeScript | App Router, standalone build. Next rewrites `/api/v1/*` to the backend, so the browser sees one origin. |
| Edge proxy | Node.js script `frontend/edge.mjs` | Listens on :3000 in front of Next.js; overwrites any client-sent `X-Forwarded-For` with the real peer address so rate limits cannot be spoofed. |
| API | Python 3.12, Django 5.1/5.2, Django REST Framework | Served by gunicorn (3 workers). Session authentication with CSRF. |
| API docs | drf-spectacular | OpenAPI schema at `/api/v1/schema/`, Swagger UI at `/api/v1/docs/`. |
| Background jobs | Celery 5.4 with Redis as broker | `acks_late`, prefetch 1, so a killed worker does not lose a task. |
| Database | PostgreSQL 16 with the pgvector extension (image `pgvector/pgvector:pg16`) | Relational data, full-text search (GIN) and vector search (HNSW). |
| Cache and queue | Redis 7 | Celery broker, login/sign-up counters (Django cache), cluster-wide LLM rate-limit slots. |
| File storage | Docker volume `storage` | Originals under random UUID keys (mode 0600). |
| AI extraction | Any OpenAI-compatible chat endpoint; default Google Gemini (`gemini-3.1-flash-lite`) | Called with `httpx`, temperature 0, JSON-schema constrained output. |
| OCR | Tesseract (English + Bengali data), `pytesseract`, OpenCV (headless), Pillow, NumPy | Runs inside the worker container. |
| Embeddings | `fastembed` with `BAAI/bge-small-en-v1.5` (384 dimensions) | Runs locally, so search text never leaves the machine. |
| Packaging | Docker Compose v2: `db`, `redis`, `backend`, `worker`, `frontend` | Optional Render blueprint in `render.yaml`. |
| Tests | pytest + pytest-django (backend), Playwright (browser) | Backend tests never call the LLM provider. |

## 2. Accounts: sign up, sign in, sessions

Purpose: private, per-user workspaces.

| Concern | Technology / approach |
|---|---|
| Users and sessions | Django `auth` (hashed passwords, server-side sessions) and `SessionAuthentication` in DRF. |
| Sign up | `POST /api/v1/auth/register` (`register_view`). Username regex and case-insensitive uniqueness, reserved-name list. Password checked by Django `AUTH_PASSWORD_VALIDATORS` (similarity, minimum length 10, common passwords, numeric). Switch: `SIGNUP_ENABLED` (closed by default). |
| CSRF | Explicit `CsrfViewMiddleware.process_view` check inside the login and register views (they are anonymous, so DRF would skip it). The frontend reads the `csrftoken` cookie and sends `X-CSRFToken`. |
| Brute-force protection | `LoginFailureLimiter` (counts only failed attempts: per username + address, per username, per address) and a coarse `LoginThrottle`, all stored in the Redis-backed Django cache. A signed `known_device` cookie (`django.core.signing`) gives a returning browser its own counter, so an attacker cannot lock the real user out. |
| Sign-up abuse protection | `SignupThrottle` for raw requests plus a cap on accounts actually created per address per hour (`SIGNUP_MAX_PER_HOUR`, a higher cap for shared private addresses). |
| Client address | `NUM_PROXIES` for DRF plus `edge.mjs`; only a trusted proxy may set the forwarded address. |
| Frontend | `app/login`, `app/signup`, `components/Shell.tsx` (redirects, avatar, sign out), `lib/api.ts` (CSRF, error handling). |

## 3. Upload and file validation

Purpose: accept good files quickly, reject bad ones with a reason, never let one bad file break a batch.

| Concern | Technology / approach |
|---|---|
| Upload endpoint | DRF `APIView` with multipart parser, `POST /api/v1/documents`, returns 202 with a per-file result and a batch id. |
| Type detection | Signature (magic bytes) sniffing in `core/pipeline/files.py`, not file extension or client MIME type. |
| Safety checks | Size limit, zip-bomb and macro checks for XLSX (`xl/vbaProject.bin`), PDF page-count limit, image pixel limit. |
| Duplicate files | SHA-256 of the content, stored on the document (`exact_duplicate_of`). |
| Storage | Random UUID keys on disk, original name kept as metadata only. |
| Hand-off | `transaction.on_commit` enqueues the Celery task only after the rows exist. |
| Frontend | Drag-and-drop zone in `app/page.tsx` using the HTML5 drag events and `FormData`. |

## 4. Reading documents (text and OCR)

Purpose: get accurate text from every kind of invoice.

| Format | Technology |
|---|---|
| Digital PDF | PyMuPDF (`fitz`) native text per page. |
| Scanned PDF / images (JPG, PNG, TIFF) | Page rendered with PyMuPDF or Pillow, preprocessed with OpenCV (EXIF rotation, upscaling of tiny images, contrast boost, noise filter, small-angle deskew), read by Tesseract through `pytesseract` (`eng+ben`). A page is OCR'd when its text layer is missing, short or mostly broken. |
| Mixed pages | Native text is kept; only large image regions not already covered by text are OCR'd. |
| Damaged text layers (for example unmapped Bangla glyphs) | Damaged lines are detected by Unicode category; only those lines are re-read by OCR, accepted only if every Latin word and number is unchanged, otherwise the broken characters are removed. |
| XLSX / XLS / CSV | openpyxl, xlrd and the Python `csv` module, keeping cell references (`sheet!A1`) for evidence. Headers are mapped by rules, the LLM is used only when no sheet is recognised. |
| Resource limits | Pixel count checked before rendering, per-page time and pixel budget for re-reads, cell and character budgets for spreadsheets. |
| Checkpointing | Each page or sheet is saved as a `SourceUnit` row as soon as it is read, so a retry or restart repeats only the missing units. |

## 5. Extraction with AI

Purpose: turn text into structured invoices that can be trusted.

| Concern | Technology / approach |
|---|---|
| Model call | `httpx` to an OpenAI-compatible `/chat/completions` endpoint (`LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY`). |
| Structured output | JSON schema response format with fallback to JSON mode, validated again locally with `jsonschema`. Prompt `extract-v1` (text in `AI/ai-disclosure.md`). |
| Rate limiting | Cluster-wide slots in Redis (`LLM_MAX_RPM`), retry with backoff and `Retry-After`. |
| Grounding | Every value must be supported by the source text and carries an evidence quote. Unsupported values and line items are dropped, missing stays null. |
| Multi-invoice files | Text is segmented, records carry source pages, and an "uncertain boundary" flag is raised when unsure. |
| Normalisation | `core/pipeline/norm.py`: Python `Decimal` for amounts, date parsing without guessing ambiguous dates, invoice-number and party-name normalisation for matching. |
| Persistence | `persist_records` replaces a document's records in one database transaction, so repeating the stage is harmless. |

## 6. Processing pipeline and reliability

| Concern | Technology / approach |
|---|---|
| Task queue | Celery task `core.process_document` with bounded retries; stages `reading -> extracting -> validating -> indexing`. |
| Progress | Status endpoint `GET /documents/<id>/status` returns stage and units done; the UI polls every 2 seconds while anything is active. |
| Crash recovery | `acks_late` plus a `worker_ready` handler in `config/celery.py` that re-enqueues documents stuck in `processing`. |
| Optimistic locking | `Record.version`; a stale write returns 409. |
| Scale evidence | 1,000-page benchmark with a mid-run worker kill (`docs/benchmarks/`). |

## 7. Validation checks and duplicates

Purpose: find errors in the document itself.

| Concern | Technology / approach |
|---|---|
| Rules | `core/validation.py`: missing fields, invalid date or number, line amount (quantity x unit price), subtotal vs lines, total vs subtotal + tax (or tax-inclusive pricing), negative amounts, uncertain fields. |
| Arithmetic | Python `Decimal` with a configurable tolerance (`AMOUNT_TOLERANCE`, default 0.01). Never floats. |
| Duplicates | Same normalised invoice number and supplier within a file or across the user's documents, with severity from supporting fields (date, total, currency). Nothing is auto-deleted. |
| Storage | `ValidationIssue` rows with rule, severity, field, expected, observed, reason and references. |
| Review state | Computed from issues and stored on records and documents (`not_required`, `pending`, `resolved`). |

## 8. Document page, evidence and corrections

| Concern | Technology / approach |
|---|---|
| Source viewer | Backend renders PDF pages to PNG on demand (PyMuPDF, DPI lowered when a page is huge) at `/documents/<id>/source`; the UI shows page images or spreadsheet cells. |
| Evidence | Each field stores a quote and a reference (page or cell). Clicking `source p1` asks the viewer to jump and highlight. |
| Editing | `PATCH /records/<id>` with a version number; Django transaction; validation re-run after save. |
| Audit trail | `Correction` rows (actor, field, old, new, time); the model output is kept immutable in `Record.extracted`. |
| Side effects of a correction | Records are re-indexed for search and affected comparisons are marked stale. |
| Frontend | `app/documents/[id]/page.tsx` (React state, no extra UI library). |

## 9. Review queue

Purpose: show only what needs a human.

Technology: a Django query over records whose review status is pending (any error or warning), paginated with DRF `PageNumberPagination`, rendered by `app/review/page.tsx`. Resolving a record updates the record and document review state in `validation.refresh_document_review`.

## 10. Search

| Mode | Technology |
|---|---|
| Keyword | PostgreSQL full-text search: `tsvector` with a GIN index using the `simple` configuration (so IDs and part numbers are not stemmed), `SearchQuery`, `SearchRank`, `SearchHeadline`. |
| Semantic | `fastembed` (`bge-small-en-v1.5`, 384 dimensions) embeds query and chunks; pgvector cosine distance with an HNSW index (`pgvector.django.CosineDistance`). |
| Hybrid | Both result lists merged and ranked together. |
| Indexing | Text split into overlapping chunks (about 900 characters, 150 overlap) plus a one-line summary per record; rebuilt when a document is processed or a record is corrected, so old versions never surface. |
| Scoping | Every query is filtered by owner. |
| Frontend | `app/search/page.tsx`. |

## 11. Comparison

| Concern | Technology / approach |
|---|---|
| Matching | `core/comparison.py`: normalised invoice number AND supplier. Ambiguity is surfaced, never guessed. |
| Compared fields | Date, supplier, customer, currency, subtotal, tax, total, line items; money compared with `Decimal`. |
| Kinds | PDF-PDF, PDF-Excel, Excel-Excel (detected from document types). |
| Results | `ComparisonMatch` rows, versioned per run (`ComparisonMatch.version`); statuses matched, mismatched, missing on either side, ambiguous, unverifiable; each difference carries a source reference for both sides. |
| Manual pairing | `ManualPairing` rows, applied on every recompute. |
| Stale state | Editing a record marks comparisons that used it `stale`; recompute runs as a Celery task (`recompute_comparison`). |
| Frontend | `app/compare/page.tsx` and `app/compare/[id]/page.tsx`. |

## 12. User interface

| Concern | Technology |
|---|---|
| Framework | Next.js 15 App Router, React 19, TypeScript (`tsc --noEmit` is the lint step). |
| Styling | One hand-written stylesheet (`app/globals.css`) with CSS variables, no CSS framework. |
| Fonts | `next/font/google` (self-hosted at build): Bricolage Grotesque (headings), IBM Plex Sans (text), IBM Plex Mono (numbers). |
| Motion | CSS keyframes and transitions only: scan animation on the auth screens, sliding navigation pill, marching drop-zone border, progress stripes. `prefers-reduced-motion` switches them off. |
| Accessibility | Labelled form controls, `role="alert"` and `role="status"` messages, visible focus rings, keyboard-operable controls. |
| State and data | React hooks and `fetch` through `lib/api.ts` (same-origin cookies, CSRF header, uniform error objects). No state library. |
| Icons and logo | Inline SVG, `app/icon.svg` as favicon. |

## 13. Security controls (summary)

CSRF on all state-changing requests, session cookies (`Secure` when `COOKIE_SECURE=1`), password hashing and validation, per-user data isolation on every query, rate limits for API, sign-in, sign-up and uploads, upload signature and size checks, resource budgets for rendering and spreadsheets, backend port bound to localhost, secrets only in `.env` (git-ignored), local embeddings, opt-in demo accounts and opt-in sign up. Details: README "Security notes".

## 14. Deployment

| Target | Files |
|---|---|
| Local / any Docker host | `docker-compose.yml`, `backend/Dockerfile`, `frontend/Dockerfile`, `.env`. |
| Render (private API + worker with disk, Postgres, Key Value, web frontend) | `render.yaml`, `backend/Dockerfile.render`, `backend/start-render.sh`. |
| Frontend on Vercel | `BACKEND_URL` must point at a reachable backend; Vercel cannot run the backend (no persistent worker, no Tesseract, no persistent disk). |
| Temporary public access | Cloudflare quick tunnel to `localhost:3000` (see `docs/coverage.md`). |

## 15. Testing and quality

| Area | Technology |
|---|---|
| Backend | pytest + pytest-django (about 100 tests: API, readers, extraction in clearly labelled fixture mode, validation, security limits). |
| Browser | Playwright end-to-end flow (login, sign up, upload, review, search, compare, access isolation). |
| Evaluation | Labelled synthetic set and runner in `AI/evaluation/`; results in `AI/evaluation/results/`. |
| Benchmark | `scripts/benchmark.py`, results in `docs/benchmarks/`. |
| Fixtures | Generated with `fixtures/generate.py` (reportlab, openpyxl, xlwt, Pillow). |

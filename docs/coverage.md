# Coverage tracker

Single progress tracker. Status: `todo` | `in-progress` | `implemented` | `verified` (only after observing the result) | `blocked`.
Last updated: 2026-12-23 (benchmark, evaluation and docs done). Schedule: 2 days from 2026-12-22 (user-set; overrides the same-day plan).

## Decisions
- Stack: Next.js (TS), Django REST Framework, Celery + Redis, PostgreSQL (FTS + pgvector), Docker Compose.
- LLM: OpenAI-compatible adapter. Default Google Gemini free tier (user has no opencode access); Groq as fallback. Base URL, key, model and `LLM_MAX_RPM` via `.env`. Free-tier prompts may be used by the provider -> synthetic data only.
- Embeddings: local sentence-transformers (`EMBEDDING_MODEL`).
- Fixture mode for offline tests is explicitly labeled; never used for live extraction.

## Blockers (environment, 2026-12-22)
| Blocker | Needed from | Status |
| --- | --- | --- |
| Docker Desktop + WSL2 | user | RESOLVED (engine 29.10.2, compose v5.8.1; verified 2026-12-23) |
| Gemini API key + model | user | RESOLVED (LLM_MODEL=gemini-3.1-flash-lite; 2.5-flash models are closed to new users) |
| Tesseract | via Docker image | RESOLVED (used in worker) |

## Requirements
| ID | Requirement | Implementation path | Test / demo | Evidence | Status |
| --- | --- | --- | --- | --- | --- |
| T1.1 | Multi-file upload, batch + doc IDs, per-file accept/reject | backend/core/views.py DocumentsView | test_api, e2e upload | docs/test-results/*; 14-file live batch: 12 accepted, 2 rejected with reasons | verified |
| T1.2 | Stream to private storage, checksum, metadata | views.py + pipeline/files.py | test_files, test_api | uuid keys, 0600, sha256 recorded | verified |
| T1.3 | Digital PDF text, page-by-page | pipeline/readers.py | test_readers; benchmark | 1000 pages read, 0 failed (docs/benchmarks) | verified |
| T1.4 | OCR for scanned/mixed PDFs, images, multi-frame TIFF, preprocessing | pipeline/ocr.py | test_readers; live scans; eval scans | eval-v1: 6 scans incl. TIFF/rotated/blurred all fields correct (synthetic) | verified |
| T1.5 | XLSX/XLS/CSV parsing, all sheets, cell refs, leading zeros | pipeline/readers.py + extract.py | test_readers; eval sheets | leading zeros kept, cell refs; eval-v1 spreadsheets correct | verified |
| T1.6 | Corrupt/encrypted/unsupported handling | files.py + tasks.py | test_files; eval invalid files | 3/3 invalid files rejected/failed with reasons; encrypted + zip-bomb in pytest | verified |
| T1.7 | Chunking, checkpoints, retries, resume, progress counts | tasks.py SourceUnit checkpoints, celery.py recovery | test_resume; benchmark kill | worker killed at ~190/1000 pages, resumed to 1000/1000 (docs/benchmarks) | verified |
| T1.8 | Multi-invoice grouping / continuation pages | extract.py segmentation | test_extract; live multi_invoice; eval multi_* | multi-invoice split verified; continuation pages with live LLM NOT tested | verified |
| T2.1 | LLM adapter, versioned prompt, JSON schema, evidence, no invention | pipeline/llm.py, extract.py | test_llm; live eval | eval-v1: 0 invented values on 8 null-labelled fields | verified |
| T2.2 | Malformed output / timeout / rate-limit handling | llm.py | test_llm (429, timeout, malformed, bad key) | pytest | verified |
| T3.1 | Decimal validation rules (arithmetic, missing, dates) | validation.py | test_validation; eval bad_arith/missing | total_mismatch 2/2; unverifiable_total on missing tax | verified |
| T3.2 | Duplicate detection (checksum + invoice) | validation.py | test_validation; eval duplicate | exact duplicate flagged | verified |
| T3.3 | PDF <-> PDF comparison (API + UI) | comparison.py + compare UI | live + e2e | identical PDFs matched | verified |
| T3.4 | PDF <-> Excel comparison (API + UI) | comparison.py | live + e2e | PDF vs Excel: delta 5.00 USD, refs p1 vs Invoices!K2 | verified |
| T3.5 | Corrections, history, stale comparisons, revalidation | views.py RecordView, comparison.py | test_api; live | 409 on stale, audit, stale flag, versions retained | verified |
| T4.1 | All /api/v1 routes + auth, review, health, OpenAPI | core/urls.py, drf-spectacular | test_api (all routes, cross-user) | /api/v1/docs/ | verified |
| T4.2 | Background processing (Celery) | Celery tasks | live + benchmark |  | verified |
| T5.1 | Schema, migrations, indexes, ER diagram | models.py, migrations, docs/architecture.md | migrate on fresh DB | ER diagram in docs/architecture.md | verified |
| T5.2 | Keyword + filter search | SearchView | test_api; live | exact id, highlight, filters | verified |
| T5.3 | Semantic (+ hybrid) search, owner scoping | indexing.py | live; test_api fallback | hybrid/semantic live; reindex-after-correction via search NOT verified | verified |
| T6.1 | Upload / progress / history / search UI | frontend app/ | e2e |  | verified |
| T6.2 | Detail view with source beside editable fields | documents/[id] | e2e |  | verified |
| T6.3 | Review queue, retry, comparison UI | review, compare pages | e2e | ambiguous-pairing screen NOT exercised in browser (API-tested) | verified |
| T6.4 | Security (auth, scoping, limits, rate limits, safe storage) | auth, throttles, scoping | test_api, e2e | cross-user 404, CSRF, throttles | verified |
| T7.1 | Synthetic fixtures + independent labels | fixtures/generate.py, AI/evaluation/make_dataset.py |  | independent labels | verified |
| T7.2 | Unit/integration tests | backend/tests | pytest | 83 passed (docs/test-results/backend-pytest.txt) | verified |
| T7.3 | Playwright E2E | frontend/e2e | playwright | 9/9 passed; docs/test-results/playwright-e2e.json | verified |
| T7.4 | ~1000-page benchmark (memory, resume) | scripts/benchmark.py |  | docs/benchmarks/README.md (extraction skipped, stated) | verified |
| T7.5 | Labeled evaluation with live pipeline | AI/evaluation/run_eval.py |  | AI/evaluation/README.md; synthetic set, perfect score is not a real-world claim | verified |

## Deliverables
| # | Deliverable | Path | Status |
| --- | --- | --- | --- |
| D1 | Git repository | / | in-progress |
| D2 | README + setup + .env.example | README.md | implemented |
| D3 | Architecture diagram + DB schema | docs/architecture.md | implemented (mermaid not rendered/checked) |
| D4 | Working backend + frontend (clean setup) | docker-compose.yml | implemented; running and tested; fresh-clone setup not re-run |
| D5 | PDF/image/Excel/CSV pipelines + both comparisons | backend/core | verified |
| D6 | Automated tests + captured results | docs/test-results/ | verified |
| D7 | Evaluation report | AI/evaluation/README.md | verified (synthetic data) |
| D8 | Recorded walkthrough | docs/recordings/e2e-run.webm | partial: unnarrated automated run; webm header OK, playback not watched |
| D9 | Prompts + AI-assistance disclosure | AI/ai-disclosure.md | implemented |

## Plan
- Day 1: env up, vertical slice (upload -> worker -> extract -> validate -> UI), all parsers, fixtures, schema/API.
- Day 2: comparisons, search, review workspace, security, tests, benchmark, evaluation, docs, walkthrough.

## Session handover (2026-12-23, later)
Run all: `docker compose up -d --build` (frontend :3000 proxies /api/v1 to backend :8000). `.env` holds the Gemini key (git-ignored). docker.exe: `C:\Users\Zarif\AppData\Local\Programs\DockerDesktop\resources\bin`.
Tests: backend `docker compose run --rm -T -v "${PWD}/backend:/app" -v "${PWD}/fixtures:/fixtures" -e FIXTURES_DIR=/fixtures backend python -m pytest -v` ; browser: `cd frontend; npx playwright test` (stack must be up; videos in frontend/test-results/video, copy in docs/recordings/e2e-run.webm).
Fixtures: `docker compose run --rm --no-deps -v "${PWD}/fixtures:/fx" backend python /fx/generate.py --out /fx`.

Done and verified: ingestion for all 7 formats, OCR, extraction (live Gemini, small sample), validation, duplicates, both comparison workflows, corrections/history/staleness, search (3 modes), security checks, frontend, 83 pytest + 9 Playwright tests.
Bugs found by tests and fixed: grounding kept a bare-quantity phantom line item; image page preview out of range returned 500; tests were reaching the live LLM (now blocked); region OCR DPI raised to 300 for mixed pages.

Done since: 1,000-page benchmark + kill/resume (docs/benchmarks), labelled evaluation (AI/evaluation/), README, architecture, ai-disclosure. Worker now re-enqueues interrupted documents on start (config/celery.py); LLM_MAX_RPM raised to 10 (no 429 seen in the 35-file eval).

Security hardening (2 rounds, from automated review): opt-in demo users with legacy-password disabling, login CSRF, failure-only login limits with known-device cookie, X-Forwarded-For not trusted by default (verified live: spoofed header does not reset the limit), backend port bound to localhost, pre-render pixel checks, workbook/CSV budgets. 92 pytest + 9 Playwright pass.

Render deploy TODO: after the first deploy, send requests with a spoofed X-Forwarded-For to the live site, observe which header value reaches the edge, and add a Render mode to frontend/edge.mjs so the per-address login limits use the real client IP (until then all Render visitors share the private-address bucket).

Deployment status: the frontend is deployed on Vercel (project `docintel-web`, root `frontend`) with `BACKEND_URL=https://placeholder.invalid`, so the pages load (/login 200) but API calls return 502. Backend host chosen: Oracle Cloud Always Free VM running `docker compose up` (not yet created). Once it exists: set `BACKEND_URL` in Vercel (production) to the VM's public https URL, set `CSRF_TRUSTED_ORIGINS` and `COOKIE_SECURE=1` on the backend, redeploy. Vercel does not run `frontend/edge.mjs`, so check which forwarded header reaches the backend before relying on per-address login limits. `render.yaml` stays as an alternative (paid).

Temporary public access: a Cloudflare quick tunnel (random *.trycloudflare.com address, changes on each start) can expose the local stack on http://localhost:3000. It needs CSRF_TRUSTED_ORIGINS=https://*.trycloudflare.com, COOKIE_SECURE=1 and non-default DEMO_PASSWORD/OTHER_PASSWORD in .env (local only, git-ignored). Verified: page loads, old demo password rejected, new password logs in through the tunnel. The tunnel only works while this PC and Docker are running.

Bangla text: the image now includes Tesseract Bengali data (`OCR_LANG=eng+ben`). PDF text layers whose Bangla glyphs have no Unicode mapping (shown as boxes, found on a real Bangladesh Railway ticket) are detected per line; the native line is kept and the broken characters removed, and an OCR re-read replaces the line only when every Latin word and number is unchanged. Verified on a synthetic page (no boxes, invoice number intact) and by 100 pytest. Not verified: the original ticket (the file was removed from storage before the fix; re-upload it to check), and the accuracy of Tesseract Bengali, which was weak on the synthetic sample. A vision-capable model reading the page image would be the stronger fix but changes the pipeline.

Sign up and UI refresh: self-service accounts (`POST /api/v1/auth/register`, page `/signup`): CSRF-protected, JSON only, rate-limited (raw requests `THROTTLE_SIGNUP` 60/min; accounts actually created `SIGNUP_MAX_PER_HOUR` 10 per address, `SIGNUP_MAX_PER_SHARED_HOUR` 60 for private addresses), username 3-64 chars `[A-Za-z0-9_.@+-]` (an email address works) unique case-insensitively with a reserved list, password checked by Django validators (min 10, not common/numeric/similar to username), signs the user in and sets the known-device cookie. Closed by default (`SIGNUP_ENABLED` must be 1; local `.env` sets it; render.yaml sets 0). Per-user upload/LLM quotas are not implemented. New accounts can spend the configured LLM key, so keep it off on a public host you do not want open. Frontend redesigned (ballpoint blue, Bricolage Grotesque / IBM Plex via next/font, scan animation on the auth screens, reduced-motion respected). Verified: 104 pytest, 10 Playwright (incl. sign up), screenshots of sign in, sign up and the app shell. Not verified: other pages (document detail, compare, search, review) after the restyle beyond the e2e flow passing, mobile layout, Safari/Firefox. E2E tests read `DEMO_PASSWORD`/`OTHER_PASSWORD` from the environment.

Naming: the product is shown as "Document Intelligence System" (browser title, top bar, sign-in panel, user manual). Internal identifiers keep the short name `docintel` on purpose (database name and user, Celery app, Render service names, Vercel project `docintel-web`, npm package name) because renaming them would break existing data and deployments.

Remaining:
1. Not verified: ambiguous-pairing screen in browser; reindex-after-correction visible in semantic search; continuation-page invoice with live LLM; clean setup from a fresh clone; mermaid rendering.
2. Narrated walkthrough recording (only the unnarrated Playwright video exists).
3. Git: nothing committed. When committing, keep AI-tool names out of commit messages and files (user rule). Do not publish the repo or upload private files without the user's approval.

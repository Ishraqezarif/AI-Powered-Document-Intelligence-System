# Architecture

## Components
| Service | Technology | Role |
|---|---|---|
| frontend | Next.js 15 (TypeScript), port 3000 | UI. Proxies `/api/v1/*` to the backend so the browser only talks to one origin (session cookie, CSRF). `edge.mjs` in front of Next sets `X-Forwarded-For` to the real client address. |
| backend | Django 5 + DRF + gunicorn, port 8000 | REST API under `/api/v1`, session auth, validation of uploads, OpenAPI via drf-spectacular. |
| worker | Celery (Redis broker, `acks_late`, prefetch 1) | Reads, OCRs, extracts, validates, indexes. Also recomputes comparisons. |
| db | PostgreSQL 16 + pgvector | All records, full-text index (GIN) and 384-dim embeddings (HNSW, cosine). |
| redis | Redis 7 | Celery broker and the cluster-wide LLM rate-limit slots. |
| storage | Docker volume `storage` | Uploaded originals under generated UUID keys (mode 0600). The user's filename is only metadata. |

External: one OpenAI-compatible LLM endpoint (default Gemini free tier). Embeddings run locally (fastembed, `BAAI/bge-small-en-v1.5`), so document text for search never leaves the machine.

## Asynchronous flow
```mermaid
sequenceDiagram
  participant U as Browser
  participant A as Django API
  participant R as Redis
  participant W as Celery worker
  participant D as PostgreSQL
  participant L as LLM endpoint
  U->>A: POST /documents (files)
  A->>A: sniff signature, size, zip/macro checks, sha256
  A->>D: Batch + Document rows (queued / rejected with reason)
  A->>R: enqueue process_document (after commit)
  A-->>U: 202 batch id, per-file accepted/rejected
  W->>R: take task
  W->>D: stage=reading; SourceUnit per page/sheet (checkpoint)
  Note over W: digital text, else OCR (preprocess), spreadsheets parsed with cell refs
  W->>D: stage=extracting
  W->>L: segmented text (throttled, retry/backoff, JSON schema)
  L-->>W: records + evidence
  W->>W: local schema validation, grounding check (drop unsupported values)
  W->>D: replace Records/LineItems atomically
  W->>D: stage=validating (Decimal rules, duplicates), then indexing (FTS + embeddings)
  W->>D: status completed | partial | failed
  U->>A: GET /documents/{id}/status (poll)
```
Resilience: a page or sheet is saved as a `SourceUnit` as soon as it is read, so a retry or a worker restart repeats only the missing units. `persist_records` replaces a document's records in one transaction, so repeating the extraction stage is harmless. On worker start, documents left in `processing` are re-enqueued (`config/celery.py`). The 1,000-page kill/resume run is in `docs/benchmarks/`.

## Data model
```mermaid
erDiagram
  USER ||--o{ BATCH : owns
  BATCH ||--o{ DOCUMENT : contains
  USER ||--o{ DOCUMENT : owns
  DOCUMENT ||--o{ SOURCE_UNIT : "pages/sheets (checkpoints)"
  DOCUMENT ||--o{ JOB_ATTEMPT : attempts
  DOCUMENT ||--o{ RECORD : "extracted invoices"
  DOCUMENT ||--o{ VALIDATION_ISSUE : has
  DOCUMENT ||--o{ CHUNK : "search chunks + embedding"
  RECORD ||--o{ LINE_ITEM : has
  RECORD ||--o{ VALIDATION_ISSUE : flagged
  RECORD ||--o{ CORRECTION : "audit trail"
  USER ||--o{ COMPARISON : owns
  COMPARISON }o--|| DOCUMENT : left
  COMPARISON }o--|| DOCUMENT : right
  COMPARISON ||--o{ COMPARISON_MATCH : "versioned results"
  COMPARISON ||--o{ MANUAL_PAIRING : "user pairings"
  COMPARISON_MATCH }o--o| RECORD : left_record
  COMPARISON_MATCH }o--o| RECORD : right_record
```
Notes:
- `Record.extracted` keeps the original model output immutable; the editable columns hold the current values; `Correction` records every change (actor, old, new); `Record.version` is an optimistic lock (a stale write gets 409).
- Amounts are stored as decimal strings and compared with `Decimal` (never floats). `original_values` keeps what was printed.
- `Document.exact_duplicate_of` links identical files by sha256; cross-file and within-file invoice duplicates are validation issues.
- `Chunk` holds text for search: a `tsvector` GIN index (`simple` config, so IDs and part numbers are not stemmed) and `vector(384)` with an HNSW cosine index.
- `ComparisonMatch.version` keeps every run; editing a record marks affected comparisons `stale` until recomputed.
Authoritative schema: `backend/core/models.py` and `backend/core/migrations/`.

## Key decisions and trade-offs
- **Grounding over fluency.** The LLM output is validated against the schema and each value must be supported by the source text; unsupported values and line items are dropped, not kept. Missing stays null.
- **Deterministic first for spreadsheets.** Headers are mapped by rules; the LLM is only used when no sheet is recognised. This is faster and avoids invented values.
- **Local embeddings** keep document text private; the cost is a slower first start (model download, cached in the `models` volume).
- **Redis + acks_late** rather than a database queue: simple and standard; the trade-off is the broker's visibility timeout after a hard kill, handled by the startup re-enqueue.
- **Session auth (not JWT)** with CSRF: the UI and API share one origin through the proxy. The demo users are seeded and for local use only.
- **Free-tier LLM** is a throttled, rate-limited dependency (`LLM_MAX_RPM`). Throughput of LLM-bound documents is set by that limit, not by the worker count.

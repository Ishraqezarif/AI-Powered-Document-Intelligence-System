# Evaluation report (dataset eval-v1)

Raw measurements: `results/eval-v1.json` (per-file results, misses, issue codes, timings).

## How it was run
- Dataset: `python AI/evaluation/make_dataset.py` (seed 101): 35 synthetic files, 31 labelled, generated from known data. Labels come from the generator, never from the pipeline output. The development fixtures in `fixtures/` use a different seed, suppliers and layouts.
- Files: 10 digital invoices (USD/EUR/GBP), 5 receipt-layout PDFs (no customer), 3 multi-invoice PDFs (8 invoices), 6 image scans (clean, rotated, blurred, noisy; PNG/JPG/TIFF), 3 missing-value files, 2 bad-arithmetic files, 2 spreadsheets (XLSX, CSV; 5 invoices), 1 exact duplicate, 3 invalid files.
- Run: `docker compose exec backend python /tmp/ev2/run_eval.py` with the real worker and the real LLM. No mock, no fixture mode. `EXTRACTION_MODE=llm`, model `gemini-3.1-flash-lite` (Gemini free tier, OpenAI-compatible endpoint), prompt `extract-v1`; spreadsheets were parsed deterministically by header mapping (`sheet-header-map-v1`, no LLM call), `LLM_MAX_RPM=10`, worker concurrency 2.
- Hardware: Intel i5-12400, 32 GB RAM, Windows 11, Docker Desktop. All 35 files were submitted in one request, so timings include queue wait.
- Scoring normalisation: strings casefolded with whitespace collapsed; amounts compared as Decimal to 2 places; dates as ISO strings; currency upper-case; invoice numbers exact (leading zeros matter). A label of null means the document does not state it, and any non-null prediction counts as an invented value. Line items match on (normalised description, amount).

## Results
| Measure | Result |
|---|---|
| Field accuracy (scored fields) | 304 / 304 |
| Per field | invoice_number 39/39, invoice_date 38/38, supplier 39/39, customer 33/33, subtotal 39/39, tax 38/38, total 39/39, currency 39/39 |
| Invoices found | 39 of 39 expected; 0 extra |
| Line items | 130 matched of 130 labelled; 130 predicted |
| Values invented where the label is null | 0 (checked 8 fields: 5 customer-less receipts, missing customer, missing date, missing tax) |
| Document status (valid, scored files) | completed 32, partial 0, failed 0 |
| Validation checks | total_mismatch raised on 2/2 bad-arithmetic files; tax stays null and `unverifiable_total` raised on the missing-tax file; the duplicate file flagged as duplicate_of the original |
| Invalid files | 2 rejected at upload with reasons, 1 corrupt PDF failed with a readable reason |
| End-to-end incl. queue wait | mean 108.8 s, p95 200.6 s, max 213.6 s (the queue was throttled to 10 LLM calls/min) |
| Processing only (start to finish) | mean 12.9 s, p95 30.0 s |
| Mean processing by kind | spreadsheet 0.5 s (deterministic, no LLM), digital 12.1 s, receipt 10.6 s, scan 12.2 s (clean) / 13.9 s (degraded), multi-invoice 34.1 s |

## How to read this
- A perfect score on this set is **not** a claim of real-world accuracy. The data is synthetic, with clean layouts and a small set (31 labelled files). The degradation is mild (a few degrees of rotation, light blur and noise). Real invoices, handwriting, stamps, tables that wrap, and non-Latin scripts are untested.
- The scoring only checks the fields listed above. It does not score VAT/tax rates, addresses, or due dates.
- Timings depend on the free-tier rate limit and on Gemini latency on that day. The mean end-to-end figure is dominated by queue wait, not processing.
- Free-tier Gemini prompts can be used by the provider to improve its products, so only synthetic documents were sent.
- The 1,000-page scale test is separate, see `docs/benchmarks/README.md`; it ran with extraction skipped.

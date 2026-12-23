import logging
import re
import time

from celery import shared_task
from django.conf import settings
from django.db import OperationalError, transaction
from django.utils import timezone

from . import indexing, validation
from .models import Document, JobAttempt, LineItem, Record, SourceUnit, ValidationIssue
from .pipeline import extract, files, llm, readers
from .pipeline.files import storage_path

log = logging.getLogger(__name__)
TAX_INCL = re.compile(r"tax[\s-]*inclusive|inclusive of (?:tax|vat|gst)|incl\.?\s*(?:tax|vat|gst)", re.I)


class ExtractionBlocked(Exception):
    pass


def _add_warning(doc, w):
    doc.refresh_from_db(fields=["warnings"])
    doc.warnings = sorted(set(doc.warnings + [w]))
    doc.save(update_fields=["warnings"])


def _stage(doc, stage):
    doc.stage = stage
    doc.save(update_fields=["stage", "updated_at"])


def _save_unit(doc, u: dict, ok=True, error=""):
    SourceUnit.objects.update_or_create(
        document=doc, kind=u["kind"], index=u["index"],
        defaults=dict(label=u.get("label", ""), text=u.get("text", "").replace("\x00", ""), method=u.get("method", ""),
                      confidence=u.get("confidence"), warnings=u.get("warnings", []), data=u.get("data"), ok=ok, error=error))


def _progress(doc):
    Document.objects.filter(pk=doc.pk).update(
        completed_units=SourceUnit.objects.filter(document=doc, ok=True).count(),
        failed_units=SourceUnit.objects.filter(document=doc, ok=False).count(), updated_at=timezone.now())


def read_units(doc: Document):
    """Stage 1 – read every unit not already checkpointed. Page-by-page, bounded memory."""
    path = storage_path(doc.storage_key)
    done = set(SourceUnit.objects.filter(document=doc, ok=True).values_list("kind", "index"))
    t = doc.detected_type
    if t == "pdf":
        pdf = readers.pdf_open(path)
        try:
            Document.objects.filter(pk=doc.pk).update(total_units=pdf.page_count)
            for i in range(pdf.page_count):
                if ("page", i + 1) in done:
                    continue
                _try_unit(doc, lambda: readers.pdf_page(pdf, i), "page", i + 1)
        finally:
            pdf.close()
    elif t in ("jpg", "png", "tiff"):
        img, n = readers.image_frames(path)
        Document.objects.filter(pk=doc.pk).update(total_units=n)
        for i in range(n):
            if ("page", i + 1) in done:
                continue
            _try_unit(doc, lambda: readers.image_frame(img, i), "page", i + 1)
    else:
        gen = {"xlsx": readers.xlsx_sheets, "xls": readers.xls_sheets, "csv": readers.csv_sheets}[t](path)
        n = 0
        for u in gen:
            n += 1
            Document.objects.filter(pk=doc.pk).update(total_units=n)
            if ("sheet", u["index"]) not in done:
                _save_unit(doc, u)
                _progress(doc)
        if n == 0:
            raise readers.Unreadable("Workbook contains no sheets.")
        if t == "xlsx":
            gaps = readers.xlsx_formula_gaps(path)
            if gaps:
                w = [f"formula_results_unavailable:{k}={v}" for k, v in gaps.items()]
                for x in w:
                    _add_warning(doc, x)
    _progress(doc)


def _try_unit(doc, fn, kind, index):
    last = None
    for attempt in range(2):
        try:
            u = fn()
            _save_unit(doc, u)
            _progress(doc)
            return
        except readers.Unreadable as e:
            last = e
            break  # deterministic failure; do not retry
        except Exception as e:  # transient (OCR timeout, etc.)
            last = e
            time.sleep(1 + attempt)
    log.warning("unit %s/%s failed for %s: %s", kind, index, doc.pk, type(last).__name__)
    _save_unit(doc, {"kind": kind, "index": index, "text": ""}, ok=False, error=f"{type(last).__name__}: {str(last)[:300]}")
    _progress(doc)


def extraction_stage(doc: Document):
    """Stage 2 – build records. Replaces any prior records atomically so retries never duplicate."""
    units = list(doc.units.filter(ok=True))
    results = []  # (vals, refs, boundary_uncertain)
    if not units or settings.EXTRACTION_MODE == "skip":
        return results
    if doc.detected_type in ("xlsx", "xls", "csv"):
        parsed = [(u, *extract.extract_from_sheet(u)) for u in units]
        any_ok = any(ok for _, _, ok in parsed)
        for u, recs, ok in parsed:
            if ok:
                for r in recs:
                    vals = extract.build_record(r, "deterministic", {"prompt_version": "sheet-header-map-v1", "model": "none"})
                    results.append((vals, [u.label or u.index], False))
            elif any_ok:
                _add_warning(doc, f"sheet_not_recognised_as_invoice_table:{u.label or u.index}")  # skipped, nothing invented
            else:
                if settings.EXTRACTION_MODE == "llm" and not llm.configured():
                    raise llm.LLMNotConfigured("LLM is not configured. Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL.")
                results += _sheet_llm(u)
    else:
        if settings.EXTRACTION_MODE == "llm" and not llm.configured():
            raise llm.LLMNotConfigured("LLM is not configured. Set LLM_BASE_URL, LLM_API_KEY and LLM_MODEL.")
        results = extract.extract_from_pages(units)
    return results


def _sheet_llm(u):
    """Unrecognised spreadsheet layout: bounded row chunks to the model; text carries cell refs for evidence."""
    out, lines, size = [], u.text.split("\n"), 0
    chunk = []
    chunks = []
    for ln in lines:
        if size + len(ln) > settings.SEGMENT_MAX_CHARS and chunk:
            chunks.append(chunk); chunk, size = [], 0
        chunk.append(ln); size += len(ln) + 1
    if chunk:
        chunks.append(chunk)
    recs = []
    for c in chunks:
        txt = "\n".join(c)
        raw, meta = llm.extract_records(txt, hint="Spreadsheet rows follow; cell refs are given as col+row.")
        for rr in raw:
            cleaned, dropped = extract.ground(rr, txt)
            cleaned["uncertain_fields"] = sorted(set((cleaned.get("uncertain_fields") or []) + dropped))
            recs.append(cleaned)
    for r in extract.merge_overlap(recs):
        out.append((extract.build_record(r, settings.EXTRACTION_MODE, meta), [u.label or u.index], False))
    return out


@transaction.atomic
def persist_records(doc, results):
    doc.records.all().delete()
    for ordinal, (vals, refs, uncertain) in enumerate(results):
        items = vals.pop("_items", [])
        vals.pop("_dropped", None)
        extracted = {k: vals.get(k) for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal",
                                              "tax", "total", "currency")}
        extracted["line_items"] = [{k: i[k] for k in ("description", "quantity", "unit_price", "amount")} for i in items]
        rec = Record(document=doc, ordinal=ordinal, extracted=extracted, source_pages=refs, boundary_uncertain=uncertain, **vals)
        validation.sync_record_keys(rec)
        rec.save()
        LineItem.objects.bulk_create([LineItem(record=rec, **i) for i in items])


def validate_stage(doc: Document):
    ValidationIssue.objects.filter(document=doc, record__isnull=True).delete()
    text = " ".join(doc.units.values_list("text", flat=True)[:50])
    incl = bool(TAX_INCL.search(text))
    for r in doc.records.all():
        _, needs = validation.run_validation(r, tax_inclusive=incl)
        r.review_status = Record.Review.PENDING if needs else Record.Review.NONE
        r.save(update_fields=["review_status"])
    for u in doc.units.filter(ok=False):
        ValidationIssue.objects.create(document=doc, rule_code="unit_failed", severity="error",
                                       field=f"{u.kind} {u.index}", reason=f"{u.kind.title()} {u.index} could not be processed: {u.error}")
    if doc.exact_duplicate_of_id:
        ValidationIssue.objects.create(document=doc, rule_code="duplicate_file", severity="warning",
                                       reason=f"Identical file (same checksum) was already uploaded as document {doc.exact_duplicate_of_id}. Not deleted.")
    validation.refresh_document_review(doc)


def _finish(doc, status, reason=""):
    doc.refresh_from_db(fields=["total_units", "completed_units", "failed_units", "warnings"])
    doc.status, doc.stage, doc.failure_reason = status, "done" if status != Document.Status.FAILED else "failed", reason
    doc.processing_finished_at = timezone.now()
    doc.save(update_fields=["status", "stage", "failure_reason", "processing_finished_at", "updated_at"])


@shared_task(bind=True, name="core.process_document", max_retries=settings.TASK_MAX_RETRIES)
def process_document(self, doc_id):
    try:
        doc = Document.objects.get(pk=doc_id)
    except Document.DoesNotExist:
        return
    if doc.status == Document.Status.REJECTED:
        return
    doc.status, doc.attempts = Document.Status.PROCESSING, doc.attempts + 1
    doc.processing_started_at = doc.processing_started_at or timezone.now()
    doc.failure_reason = ""
    doc.save(update_fields=["status", "attempts", "processing_started_at", "failure_reason", "updated_at"])
    att = JobAttempt.objects.create(document=doc, attempt_no=doc.attempts, stage="start", status="started")
    blocked = ""
    try:
        _stage(doc, "reading")
        read_units(doc)
        if doc.units.filter(ok=True).count() == 0:
            raise readers.Unreadable("No page or sheet could be read from this file.")
        _stage(doc, "extracting")
        try:
            results = extraction_stage(doc)
            persist_records(doc, results)
            if settings.EXTRACTION_MODE == "skip":
                _add_warning(doc, "extraction_skipped_by_configuration")
        except llm.LLMNotConfigured as e:
            blocked = str(e)
        _stage(doc, "validating")
        validate_stage(doc)
        _stage(doc, "indexing")
        emb_ok = indexing.index_document(doc)
        if not emb_ok:
            _add_warning(doc, "embeddings_unavailable")
        doc.refresh_from_db(fields=["failed_units"])
        partial = bool(doc.failed_units or blocked)
        _finish(doc, Document.Status.PARTIAL if partial else Document.Status.COMPLETED,
                blocked or (f"{doc.failed_units} unit(s) failed" if doc.failed_units else ""))
        att.status = "ok"
    except readers.Unreadable as e:
        _finish(doc, Document.Status.FAILED, str(e)); att.status, att.error = "failed", str(e)
    except (llm.LLMError, OperationalError) as e:
        att.status, att.error = "failed", str(e)[:500]
        transient = getattr(e, "transient", True)
        if transient and self.request.retries < settings.TASK_MAX_RETRIES:
            att.finished_at = timezone.now(); att.save()
            doc.stage = "retrying"; doc.failure_reason = str(e)[:300]; doc.save(update_fields=["stage", "failure_reason"])
            raise self.retry(exc=e, countdown=min(30 * 2 ** self.request.retries, 300))
        _finish(doc, Document.Status.FAILED, str(e)[:500])
    except Exception as e:
        log.exception("process_document failed %s", doc_id)
        _finish(doc, Document.Status.FAILED, f"Unexpected error: {type(e).__name__}")
        att.status, att.error = "failed", f"{type(e).__name__}: {str(e)[:400]}"
    att.finished_at = timezone.now()
    att.stage = doc.stage
    att.save()


@shared_task(name="core.recompute_comparison")
def recompute_comparison(cid):
    from .comparison import run_comparison
    run_comparison(cid)

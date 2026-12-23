"""Deterministic Decimal validation. Rounding/tolerance: amounts are compared with an absolute tolerance of
AMOUNT_TOLERANCE (default 0.01 = one minor unit for 2-decimal currencies; 1 for zero-decimal currencies like JPY/KRW).
Nothing here substitutes calculated values for source values; ambiguous cases are reported as `unverifiable_*`."""
from decimal import Decimal

from django.conf import settings

from .models import Comparison, Document, Record, ValidationIssue
from .pipeline.norm import norm_invoice_number, norm_party, parse_amount

REQUIRED_ERR = ("invoice_number", "supplier_name", "total")
REQUIRED_WARN = ("invoice_date", "customer_name", "currency", "subtotal", "tax")
ZERO_DEC = {"JPY", "KRW"}


def tolerance(currency):
    return Decimal(1) if currency in ZERO_DEC else settings.AMOUNT_TOLERANCE


def _issue(rule, sev, field="", expected="", observed="", reason="", refs=None):
    return dict(rule_code=rule, severity=sev, field=field, expected=str(expected), observed=str(observed),
                reason=reason, source_refs=refs or [])


def check_record(rec, items, tax_inclusive=False):
    """Pure function: returns a list of issue dicts for a record + line items (list of dicts)."""
    out = []
    tol = tolerance(rec.currency)
    refs = [e.get("ref") for e in (rec.evidence or {}).values() if isinstance(e, dict) and e.get("ref")][:5]
    for f in REQUIRED_ERR:
        if getattr(rec, f) in (None, ""):
            out.append(_issue("missing_field", "error", f, reason=f"Required field '{f}' is missing."))
    for f in REQUIRED_WARN:
        if getattr(rec, f) in (None, ""):
            out.append(_issue("missing_field", "warning", f, reason=f"Field '{f}' is missing."))
    for f in rec.uncertain_fields or []:
        ov = (rec.original_values or {}).get(f)
        if f == "invoice_date" and ov:
            out.append(_issue("invalid_date", "warning", f, observed=ov, reason="Date is ambiguous or not a valid calendar date; not guessed."))
        elif f in ("subtotal", "tax", "total") and ov is not None and getattr(rec, f) is None:
            out.append(_issue("invalid_number", "error", f, observed=ov, reason=f"'{ov}' could not be read as a number."))
        else:
            out.append(_issue("uncertain_field", "warning", f, observed=ov if ov is not None else "",
                              reason="Extraction marked this field as uncertain or with conflicting evidence."))
    sub, tax, tot = (parse_amount(getattr(rec, f)) for f in ("subtotal", "tax", "total"))
    for f, v in (("subtotal", sub), ("tax", tax), ("total", tot)):
        if v is not None and v < 0:
            out.append(_issue("negative_amount", "warning", f, observed=v, reason=f"{f} is negative (credit note?)."))

    line_sum, lines_ok = Decimal(0), bool(items)
    for it in items:
        q, p, a = parse_amount(it.get("quantity")), parse_amount(it.get("unit_price")), parse_amount(it.get("amount"))
        ref = it.get("source_ref") or f"line {it.get('position', 0) + 1}"
        if a is None:
            lines_ok = False
        else:
            line_sum += a
        if q is not None and p is not None and a is not None:
            exp = q * p
            if abs(exp - a) > tol:
                out.append(_issue("line_amount_mismatch", "error", f"line_items[{it.get('position', 0)}].amount", exp, a,
                                  f"quantity × unit price = {exp} but line amount is {a}.", [ref]))
        elif (q is None or p is None) and a is not None:
            pass  # amount alone cannot be cross-checked; not an error
    if items and not lines_ok:
        out.append(_issue("unverifiable_lines", "info", "line_items", reason="Some line amounts are missing; line sum cannot be verified."))
    if lines_ok and sub is not None:
        if abs(line_sum - sub) > tol:
            out.append(_issue("subtotal_mismatch", "error", "subtotal", line_sum, sub,
                              f"Sum of line amounts is {line_sum} but subtotal is {sub}.", refs))
    elif not items and sub is not None:
        out.append(_issue("unverifiable_lines", "info", "line_items", reason="No line items found; subtotal cannot be checked against lines."))

    if tax_inclusive and tot is not None and (sub is not None or lines_ok):
        base = sub if sub is not None else line_sum
        if abs(base - tot) > tol:
            out.append(_issue("total_mismatch", "error", "total", base, tot, "Tax-inclusive pricing: total should equal subtotal.", refs))
    elif sub is not None and tax is not None and tot is not None:
        if abs(sub + tax - tot) > tol:
            out.append(_issue("total_mismatch", "error", "total", sub + tax, tot,
                              f"Subtotal {sub} + tax {tax} = {sub + tax} but total is {tot}.", refs))
    elif tot is not None and (sub is not None or lines_ok):
        base = sub if sub is not None else line_sum
        if tax is None:
            out.append(_issue("unverifiable_total", "info", "tax", reason=(
                "Tax is missing (not assumed to be zero), so subtotal + tax = total cannot be verified."
                + (" Total equals subtotal." if abs(base - tot) <= tol else ""))))
    return out


def run_validation(record: Record, tax_inclusive=False):
    """Recompute issues for a record (replacing old ones) and set its review status."""
    ValidationIssue.objects.filter(record=record).delete()
    items = list(record.line_items.values("position", "description", "quantity", "unit_price", "amount", "source_ref"))
    issues = check_record(record, items, tax_inclusive)
    issues += duplicate_issues(record)
    if record.boundary_uncertain:
        issues.append(_issue("uncertain_boundary", "warning", reason="Invoice boundaries in this file are uncertain; confirm pages belong to one invoice."))
    ValidationIssue.objects.bulk_create([ValidationIssue(document=record.document, record=record, **i) for i in issues])
    needs = any(i["severity"] in ("error", "warning") for i in issues)
    return issues, needs


def duplicate_issues(record: Record):
    out = []
    num, sup = norm_invoice_number(record.invoice_number), norm_party(record.supplier_name)
    if not num:
        return out
    same_doc = Record.objects.filter(document=record.document, invoice_number_norm=num).exclude(pk=record.pk)
    if same_doc.exists():
        out.append(_issue("duplicate_within_file", "error", "invoice_number", observed=record.invoice_number,
                          reason="Another record in this file has the same invoice number."))
    others = (Record.objects.filter(document__owner=record.document.owner, invoice_number_norm=num, supplier_norm=sup)
              .exclude(document=record.document).select_related("document"))
    for o in others:
        pair = Comparison.objects.filter(owner=record.document.owner).filter(
            left=record.document, right=o.document) | Comparison.objects.filter(
            owner=record.document.owner, left=o.document, right=record.document)
        if pair.exists():
            continue  # deliberate comparison copy, not a duplicate submission
        support = [k for k in ("invoice_date", "total", "currency") if getattr(o, k) and getattr(o, k) == getattr(record, k)]
        sev = "error" if len(support) >= 2 else "warning"
        out.append(_issue("duplicate_invoice", sev, "invoice_number", observed=record.invoice_number,
                          reason=f"Same supplier and invoice number as {o.document.original_filename} (record {o.pk}); "
                                 f"matching: {', '.join(support) or 'none of date/total/currency'}. Not deleted — review.",
                          refs=[f"document:{o.document_id}"]))
    return out


def sync_record_keys(record: Record):
    record.invoice_number_norm = norm_invoice_number(record.invoice_number)
    record.supplier_norm = norm_party(record.supplier_name)
    t = parse_amount(record.total)
    record.total_num = t


def refresh_document_review(doc: Document):
    pend = doc.records.filter(review_status=Record.Review.PENDING).exists()
    doc_issue = doc.issues.filter(record__isnull=True, severity__in=["error", "warning"]).exists()
    if pend or doc_issue or doc.failed_units:
        if doc.review_status != Document.Review.RESOLVED or pend:
            doc.review_status = Document.Review.PENDING
    elif doc.review_status == Document.Review.PENDING:
        doc.review_status = Document.Review.RESOLVED
    doc.save(update_fields=["review_status", "updated_at"])

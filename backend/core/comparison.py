"""Record-level comparison between two processed documents (PDF<->PDF, PDF<->Excel, ...).
Matching is by normalized invoice number (leading zeros preserved) AND supplier; the same number under a
different supplier is never silently matched. Ambiguity is surfaced for manual pairing."""
from collections import defaultdict
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from .models import Comparison, ComparisonMatch, Document, ManualPairing, Record
from .pipeline.norm import norm_party, parse_amount

SHEET_TYPES = {"xlsx", "xls", "csv"}
FIELDS = ["invoice_date", "supplier_name", "customer_name", "currency", "subtotal", "tax", "total"]
MONEY = {"subtotal", "tax", "total"}


def kind_of(left: Document, right: Document):
    ls, rs = left.detected_type in SHEET_TYPES, right.detected_type in SHEET_TYPES
    if not ls and not rs:
        return "pdf_pdf"
    if ls != rs:
        return "pdf_excel"
    return "excel_excel"


def snapshot(r: Record):
    return {"id": r.pk, "version": r.version, "document": str(r.document_id), "invoice_number": r.invoice_number,
            **{f: getattr(r, f) for f in FIELDS}, "evidence": r.evidence, "source_pages": r.source_pages,
            "original_values": r.original_values,
            "line_items": list(r.line_items.values("position", "description", "quantity", "unit_price", "amount", "source_ref"))}


def _ref(snap, field):
    ev = (snap.get("evidence") or {}).get(field)
    if isinstance(ev, dict) and ev.get("ref"):
        return ev["ref"]
    return ", ".join(f"p{p}" if isinstance(p, int) else str(p) for p in snap.get("source_pages", [])) or None


def compare_values(ls, rs):
    diffs = []
    for f in FIELDS:
        a, b = ls.get(f), rs.get(f)
        d = {"field": f, "left": a, "right": b, "left_raw": (ls.get("original_values") or {}).get(f),
             "right_raw": (rs.get("original_values") or {}).get(f), "left_ref": _ref(ls, f), "right_ref": _ref(rs, f)}
        if a in (None, "") or b in (None, ""):
            d["status"] = "unverifiable"
        elif f in MONEY:
            x, y = parse_amount(a), parse_amount(b)
            if x is None or y is None:
                d["status"] = "unverifiable"
            else:
                d["status"] = "equal" if x == y else "mismatch"
                if x != y:
                    d["delta"] = format(y - x, "f")
                    d["currency"] = ls.get("currency") or rs.get("currency")
        elif f in ("supplier_name", "customer_name"):
            d["status"] = "equal" if norm_party(a) == norm_party(b) else "mismatch"
        else:
            d["status"] = "equal" if str(a).upper() == str(b).upper() else "mismatch"
        diffs.append(d)
    diffs += compare_items(ls.get("line_items", []), rs.get("line_items", []), ls, rs)
    return diffs


def compare_items(litems, ritems, ls, rs):
    out, used = [], set()
    key = lambda i: norm_party(i.get("description")) or f"#{i.get('position')}"
    rmap = defaultdict(list)
    for j, it in enumerate(ritems):
        rmap[key(it)].append(j)
    for it in litems:
        cands = [j for j in rmap.get(key(it), []) if j not in used]
        if not cands:
            out.append({"field": "line_item", "status": "missing_right", "left": it.get("description"), "right": None,
                        "left_ref": it.get("source_ref"), "right_ref": None})
            continue
        j = cands[0]; used.add(j); other = ritems[j]
        for f in ("quantity", "unit_price", "amount"):
            a, b = parse_amount(it.get(f)), parse_amount(other.get(f))
            st = "unverifiable" if a is None or b is None else ("equal" if a == b else "mismatch")
            if st != "equal":
                out.append({"field": f"line_item.{f}", "item": it.get("description"), "status": st, "left": it.get(f),
                            "right": other.get(f), "delta": format(b - a, "f") if st == "mismatch" else None,
                            "left_ref": it.get("source_ref"), "right_ref": other.get("source_ref")})
    for j, it in enumerate(ritems):
        if j not in used:
            out.append({"field": "line_item", "status": "missing_left", "left": None, "right": it.get("description"),
                        "left_ref": None, "right_ref": it.get("source_ref")})
    return out


def pair_status(diffs):
    if any(d["status"] in ("mismatch", "missing_left", "missing_right") for d in diffs):
        return "mismatched"
    total = next((d for d in diffs if d["field"] == "total"), None)
    if total and total["status"] == "unverifiable":
        return "unverifiable"
    return "matched"


def _score(l: Record, r: Record):
    return sum([bool(l.invoice_date and l.invoice_date == r.invoice_date), bool(l.total and parse_amount(l.total) == parse_amount(r.total)),
                bool(l.currency and l.currency == r.currency)])


def run_comparison(cid):
    try:
        with transaction.atomic():
            _run(cid)
    except Exception as e:
        Comparison.objects.filter(pk=cid).update(status="failed", error=f"{type(e).__name__}: {str(e)[:300]}")
        raise


def _run(cid):
    c = Comparison.objects.select_for_update().get(pk=cid)
    c.status = "running"
    if True:
        L = list(Record.objects.filter(document=c.left).prefetch_related("line_items"))
        R = list(Record.objects.filter(document=c.right).prefetch_related("line_items"))
        manual = {p.left_record_id: p.right_record_id for p in c.pairings.all()}
        rid = {r.pk: r for r in R}
        by_num = defaultdict(list)
        for r in R:
            by_num[r.invoice_number_norm].append(r)
        used, rows = set(), []

        def add(status, l, r, diffs=(), cands=(), is_manual=False, note=""):
            rows.append(dict(status=status, left=l, right=r, differences=list(diffs), candidates=list(cands), manual=is_manual,
                             note=note))

        # manual decisions first so they claim their partners
        for l in L:
            if l.pk in manual:
                rr = rid.get(manual[l.pk]) if manual[l.pk] else None
                if rr is not None:
                    used.add(rr.pk)
        for l in L:
            if l.pk in manual:
                rr = rid.get(manual[l.pk]) if manual[l.pk] else None
                if rr is None:
                    add("missing_right", l, None, is_manual=True, note="Marked as having no counterpart.")
                else:
                    d = compare_values(snapshot(l), snapshot(rr))
                    add(pair_status(d), l, rr, d, is_manual=True)
                continue
            num = l.invoice_number_norm
            if not num:
                add("unverifiable", l, None, note="Left record has no invoice number; cannot be matched.")
                continue
            cands = [r for r in by_num.get(num, []) if r.pk not in used]
            if not cands:
                add("missing_right", l, None, note="No record with this invoice number on the other side.")
                continue
            same = [r for r in cands if r.supplier_norm and l.supplier_norm and r.supplier_norm == l.supplier_norm]
            unknown = [r for r in cands if not r.supplier_norm or not l.supplier_norm]
            if len(same) == 1:
                rr = same[0]
            elif len(same) > 1:
                ranked = sorted(same, key=lambda r: -_score(l, r))
                if _score(l, ranked[0]) > _score(l, ranked[1]):
                    rr = ranked[0]
                else:
                    add("ambiguous", l, None, cands=[r.pk for r in same], note="Several records share number and supplier.")
                    continue
            elif unknown:
                add("ambiguous", l, None, cands=[r.pk for r in unknown], note="Supplier missing on one side; cannot confirm the pairing.")
                continue
            else:
                add("missing_right", l, None, cands=[r.pk for r in cands],
                    note="Same invoice number exists on the other side but under a different supplier; not matched.")
                continue
            used.add(rr.pk)
            d = compare_values(snapshot(l), snapshot(rr))
            add(pair_status(d), l, rr, d)
        for r in R:
            if r.pk not in used:
                add("missing_left", None, r, note="No counterpart on the left side.")

        version = c.version + 1
        counts = defaultdict(int)
        objs = []
        for row in rows:
            counts[row["status"]] += 1
            objs.append(ComparisonMatch(
                comparison=c, version=version, status=row["status"], left_record=row["left"], right_record=row["right"],
                differences=row["differences"], candidates=row["candidates"], manual=row["manual"],
                left_snapshot=snapshot(row["left"]) if row["left"] else {},
                right_snapshot=({**snapshot(row["right"]), "note": row["note"]} if row["right"] else {"note": row["note"]})))
        ComparisonMatch.objects.bulk_create(objs)
        hist = (c.summary or {}).get("history", [])
        now = timezone.now()
        hist.append({"version": version, "counts": dict(counts), "computed_at": now.isoformat()})
        c.summary = {"counts": dict(counts), "total": len(rows), "history": hist}
        c.version, c.status, c.stale, c.computed_at, c.error = version, "done", False, now, ""
        c.save()


def mark_stale(doc_ids):
    Comparison.objects.filter(left_id__in=doc_ids).update(stale=True)
    Comparison.objects.filter(right_id__in=doc_ids).update(stale=True)

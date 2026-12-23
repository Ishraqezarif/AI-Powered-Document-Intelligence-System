"""Turn source units into logical invoice records (never inventing values)."""
import logging
import re
from collections import OrderedDict
from decimal import Decimal

from django.conf import settings

from . import llm
from .norm import (fmt_amount, norm_invoice_number, norm_party, normalize_currency, parse_amount, parse_date)

log = logging.getLogger(__name__)

HEADER_RE = re.compile(r"\b(tax\s+invoice|invoice|receipt|credit\s+note|bill)\b", re.I)
NUMBER_RE = re.compile(r"\b(?:invoice|receipt|bill|inv)\s*(?:no\.?|number|num|#|:)\s*[:#]?\s*([A-Z0-9][A-Z0-9\-/_.]{1,30})", re.I)
CONT_RE = re.compile(r"\bpage\s+(\d+)\s+(?:of|/)\s+(\d+)\b|\bcontinued\b", re.I)


# ------------------------------------------------------------------ segmentation
def segment_pages(units):
    """Group page units into candidate logical invoices. Returns list of dicts:
    {pages:[unit,...], uncertain: bool, reason}. Heuristic and cheap: no model calls."""
    segs, cur = [], None
    for u in units:
        head = u.text[:700]
        has_header = bool(HEADER_RE.search(head))
        m = NUMBER_RE.search(u.text[:1500])
        num = norm_invoice_number(m.group(1)) if m else None
        cont = CONT_RE.search(u.text)
        pg_no = int(cont.group(1)) if cont and cont.group(1) else None
        starts = cur is None or (has_header and num and (cur["num"] is None or num != cur["num"]) and pg_no in (None, 1))
        if cur is not None and not starts and has_header and num and num == cur["num"]:
            starts = False  # same invoice number repeated in running header => continuation
        if starts:
            cur = {"pages": [u], "num": num, "uncertain": False, "reason": ""}
            if cur["num"] is None and not has_header:
                cur["uncertain"], cur["reason"] = True, "no invoice header or number on first page of segment"
            segs.append(cur)
        else:
            cur["pages"].append(u)
            if has_header and not num:
                cur["uncertain"], cur["reason"] = True, f"page {u.index} looks like a new document but has no invoice number"
            elif num and cur["num"] and num != cur["num"]:
                cur["uncertain"], cur["reason"] = True, f"page {u.index} carries a different invoice number"
            if cur["num"] is None and num:
                cur["num"] = num
    return segs


def windows(pages):
    """Bounded windows (<= SEGMENT_MAX_PAGES pages and <= SEGMENT_MAX_CHARS chars) with a 1-page overlap."""
    out, cur, chars = [], [], 0
    for p in pages:
        n = len(p.text)
        if cur and (len(cur) >= settings.SEGMENT_MAX_PAGES or chars + n > settings.SEGMENT_MAX_CHARS):
            out.append(cur)
            cur, chars = [cur[-1]], len(cur[-1].text)
        cur.append(p)
        chars += n
    if cur:
        out.append(cur)
    return out


def _page_text(pages):
    return "\n".join(f"--- PAGE {p.index} ---\n{p.text[:settings.SEGMENT_MAX_CHARS]}" for p in pages)


# ------------------------------------------------------------------ grounding
def _nums_in(text):
    return {parse_amount(m) for m in re.findall(r"[\d][\d.,]*\d|\d", text)} - {None}


def _compact(s):
    return re.sub(r"\s+", "", str(s)).lower()


def ground(rec: dict, text: str):
    """Drop values not supported by the source text. Returns (cleaned, dropped_fields)."""
    dropped = []
    ctext = _compact(text)
    nums = None
    out = dict(rec)
    for f in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "currency"):
        v = out.get(f)
        if v and _compact(v) not in ctext:
            if f == "currency" and normalize_currency(v) and (normalize_currency(v).lower() in ctext):
                continue
            if f == "invoice_date" and parse_date(v) and _date_supported(parse_date(v), text):
                continue
            out[f] = None
            dropped.append(f)
    for f in ("subtotal", "tax", "total"):
        v = out.get(f)
        if v is not None:
            nums = nums or _nums_in(text)
            d = parse_amount(v)
            if d is None or d not in nums:
                out[f] = None
                dropped.append(f)
    items = []
    for it in out.get("line_items") or []:
        it = dict(it)
        nums = nums or _nums_in(text)
        for f in ("quantity", "unit_price", "amount"):
            d = parse_amount(it.get(f)) if it.get(f) is not None else None
            if it.get(f) is not None and (d is None or d not in nums):
                it[f] = None
                dropped.append(f"line_items.{f}")
        if it.get("description") and _compact(it["description"])[:20] not in ctext:
            it["description"] = None
            dropped.append("line_items.description")
        if it.get("description") or it.get("amount"):  # a bare quantity/price is not evidence of a real line
            items.append(it)
    out["line_items"] = items
    return out, dropped


def _date_supported(iso, text):
    y, m, d = iso.split("-")
    pats = [iso, f"{int(d)}/{int(m)}/{y}", f"{d}/{m}/{y}", f"{int(m)}/{int(d)}/{y}", f"{m}/{d}/{y}"]
    t = text.lower()
    if any(p in t for p in pats):
        return True
    mon = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"][int(m) - 1]
    return bool(re.search(rf"\b0?{int(d)}\b\W+{mon}\w*\W+{y}|{mon}\w*\W+0?{int(d)}\W+{y}", t))


# ------------------------------------------------------------------ record building
def build_record(raw: dict, mode: str, meta: dict, pages=None):
    """Normalize a model/parser record dict into column values. Original strings retained."""
    uncertain = list(raw.get("uncertain_fields") or [])
    orig = {k: raw.get(k) for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal",
                                    "tax", "total", "currency")}
    date_iso = parse_date(raw.get("invoice_date"))
    if raw.get("invoice_date") and not date_iso:
        uncertain.append("invoice_date")
    cur = normalize_currency(raw.get("currency"))
    if raw.get("currency") and not cur:
        uncertain.append("currency")
    vals = {"invoice_number": (raw.get("invoice_number") or None), "invoice_date": date_iso,
            "supplier_name": raw.get("supplier_name") or None, "customer_name": raw.get("customer_name") or None,
            "currency": cur}
    for f in ("subtotal", "tax", "total"):
        d = parse_amount(raw.get(f))
        if raw.get(f) is not None and d is None:
            uncertain.append(f)
        vals[f] = fmt_amount(d)
    items = []
    for i, it in enumerate(raw.get("line_items") or []):
        items.append({"position": i, "description": it.get("description"),
                      "quantity": fmt_amount(parse_amount(it.get("quantity"))),
                      "unit_price": fmt_amount(parse_amount(it.get("unit_price"))),
                      "amount": fmt_amount(parse_amount(it.get("amount"))),
                      "source_ref": it.get("ref") or "", "original": {k: it.get(k) for k in ("quantity", "unit_price", "amount")}})
    vals.update(original_values=orig, evidence=raw.get("evidence") or {}, uncertain_fields=sorted(set(uncertain)),
                prompt_version=meta.get("prompt_version", ""), model_name=meta.get("model", ""), mode=mode)
    vals["_items"] = items
    return vals


def merge_overlap(records):
    """Merge records from overlapping windows that carry the same invoice number; dedupe line items."""
    merged = OrderedDict()
    out = []
    for r in records:
        key = norm_invoice_number(r.get("invoice_number")) or None
        if key and key in merged:
            base = merged[key]
            seen = {(norm_party(i.get("description")), i.get("quantity"), i.get("unit_price"), i.get("amount")) for i in base["line_items"]}
            for it in r.get("line_items") or []:
                k = (norm_party(it.get("description")), it.get("quantity"), it.get("unit_price"), it.get("amount"))
                if k not in seen:
                    base["line_items"].append(it); seen.add(k)
            for f in ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"):
                if base.get(f) in (None, "") and r.get(f):
                    base[f] = r[f]
                elif r.get(f) and base.get(f) and r[f] != base[f] and f in ("subtotal", "tax", "total"):
                    base.setdefault("uncertain_fields", []).append(f)  # conflicting evidence across windows
            base["evidence"] = {**r.get("evidence", {}), **base.get("evidence", {})}
            continue
        r = {**r, "line_items": list(r.get("line_items") or [])}
        if key:
            merged[key] = r
        out.append(r)
    return out


def extract_from_pages(units):
    """Returns list of (record_vals, pages, boundary_uncertain). Calls the model per bounded window."""
    results = []
    if settings.EXTRACTION_MODE == "skip":
        return results
    for seg in segment_pages(units):
        recs, meta, text_all = [], {}, _page_text(seg["pages"])
        for win in windows(seg["pages"]):
            raw_list, meta = llm.extract_records(_page_text(win))
            for rr in raw_list:
                cleaned, dropped = ground(rr, _page_text(win))
                cleaned["uncertain_fields"] = sorted(set((cleaned.get("uncertain_fields") or []) + dropped))
                cleaned["_dropped"] = dropped
                recs.append(cleaned)
        multi = len(recs) > 1 and len({norm_invoice_number(r.get("invoice_number")) for r in recs}) > 1
        for r in merge_overlap(recs):
            vals = build_record(r, settings.EXTRACTION_MODE, meta)
            vals["_dropped"] = r.get("_dropped", [])
            results.append((vals, [p.index for p in seg["pages"]], seg["uncertain"] or multi))
    return results


# ------------------------------------------------------------------ spreadsheets
SYN = {
    "invoice_number": ["invoice number", "invoice no", "invoice no.", "invoice #", "invoice id", "invoice", "inv no", "inv #", "inv number", "inv"],
    "invoice_date": ["invoice date", "date", "inv date", "issue date", "issued"],
    "supplier_name": ["supplier", "supplier name", "vendor", "vendor name", "seller", "from"],
    "customer_name": ["customer", "customer name", "client", "bill to", "buyer", "to"],
    "subtotal": ["subtotal", "sub total", "net", "net amount", "invoice subtotal"],
    "tax": ["tax", "vat", "gst", "tax amount", "sales tax", "invoice tax"],
    "total": ["invoice total", "grand total", "total amount", "total due", "total", "gross", "invoice amount"],
    "currency": ["currency", "ccy", "curr"],
    "description": ["description", "item", "item description", "product", "details", "line description"],
    "quantity": ["quantity", "qty", "units"],
    "unit_price": ["unit price", "price", "rate", "unit cost"],
    "amount": ["line total", "line amount", "amount", "extended", "ext amount", "line price"],
}


def _hdr(s):
    return re.sub(r"\s+", " ", re.sub(r"[_]", " ", str(s or "")).strip().lower())


def detect_header(rows):
    """Find the header row: the first of the top 30 rows matching >=3 known column names. Returns (row_idx, {field: col_letter})."""
    for ri, r in enumerate(rows[:30]):
        mapping = {}
        for ref, v in r["cells"].items():
            col = re.match(r"[A-Z]+", ref).group()
            h = _hdr(v)
            for field, names in SYN.items():
                if h in names and field not in mapping:
                    mapping[field] = col
                    break
        if len(mapping) >= 3 and ("invoice_number" in mapping or "total" in mapping):
            return ri, mapping
    return None, None


def _getter(row, mapping):
    """Bind this row's cells now (a bare lambda in the loop would late-bind to the last row)."""
    cells, rn = row["cells"], row["row"]
    return lambda f: (cells.get(f"{mapping[f]}{rn}") if f in mapping else None)


def extract_from_sheet(unit):
    """Deterministic extraction grouped by invoice number. Returns (records, ok). ok False => header not recognised."""
    rows = unit.data or []
    hi, mapping = detect_header(rows)
    if hi is None:
        return [], False
    groups = OrderedDict()
    for r in rows[hi + 1:]:
        get = _getter(r, mapping)
        num = get("invoice_number")
        if num is None or str(num).strip() == "":
            if groups:  # blank invoice cell => continuation of previous invoice
                num = next(reversed(groups))
            else:
                continue
        g = groups.setdefault(str(num).strip(), {"rows": []})
        g["rows"].append((r["row"], get, mapping))
    out = []
    for num, g in groups.items():
        rec = {"invoice_number": num, "line_items": [], "evidence": {}, "uncertain_fields": []}
        def ref(rown, field, m):
            return f"{unit.label}!{m[field]}{rown}"
        rec["evidence"]["invoice_number"] = {"ref": ref(g["rows"][0][0], "invoice_number", mapping) if "invoice_number" in mapping else None, "excerpt": num}
        for f in ("invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"):
            if f not in mapping:
                continue
            vals = [(rn, get(f)) for rn, get, _ in g["rows"] if get(f) not in (None, "")]
            if not vals:
                continue
            distinct = {str(v) for _, v in vals}
            rec[f] = str(vals[0][1])
            rec["evidence"][f] = {"ref": f"{unit.label}!{mapping[f]}{vals[0][0]}", "excerpt": str(vals[0][1])}
            if len(distinct) > 1:
                if f == "total" and "amount" not in mapping and len(g["rows"]) > 1:
                    # a lone "Total" column that varies per row is a line total, not the invoice total
                    rec.pop("total"); rec["evidence"].pop("total", None)
                    rec["uncertain_fields"].append("total")
                else:
                    rec["uncertain_fields"].append(f)  # conflicting evidence inside the group
        for rn, get, m in g["rows"]:
            if any(f in m for f in ("description", "quantity", "unit_price", "amount")):
                amount = get("amount")
                if amount is None and "total" in mapping and "amount" not in mapping and len(g["rows"]) > 1:
                    amount = get("total")
                it = {"description": get("description"), "quantity": get("quantity"), "unit_price": get("unit_price"),
                      "amount": amount, "ref": f"{unit.label}!row{rn}"}
                if any(it[k] not in (None, "") for k in ("description", "quantity", "unit_price", "amount")):
                    rec["line_items"].append({k: (None if v in ("",) else v) for k, v in it.items()})
        out.append(rec)
    return out, True

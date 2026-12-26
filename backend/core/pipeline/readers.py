"""Per-format unit readers. Each yields dicts describing one unit (page/sheet), one at a time,
so memory stays bounded. Callers checkpoint every yielded unit."""
import time
import unicodedata
import csv
import io
import re
from decimal import Decimal, InvalidOperation

import fitz  # PyMuPDF
from django.conf import settings
from PIL import Image, ImageSequence

from . import files
from .ocr import ocr_image

Image.MAX_IMAGE_PIXELS = settings.MAX_IMAGE_PIXELS


class Unreadable(Exception):
    pass


def _bad_text(t: str) -> bool:
    """Native text that is mostly replacement/control characters is a failed text layer."""
    if not t:
        return True
    good = sum(1 for c in t if unicodedata.category(c)[0] in "LMN" or c.isspace() or c in ".,:;-/$%()#&@'\"")
    return good / max(1, len(t)) < 0.7


def _damaged_text(t: str) -> bool:
    """A text layer that is mostly fine but contains unmapped glyphs (replacement, private-use, unassigned or control
    characters), typical of non-Latin scripts in PDFs without a proper Unicode map. Such a page is read with OCR."""
    return sum(1 for c in t if _is_broken_char(c)) >= 2


def pdf_open(path):
    try:
        doc = fitz.open(str(path))
    except Exception as e:
        raise Unreadable(f"PDF is corrupt or unreadable: {e}")
    if doc.needs_pass or doc.is_encrypted:
        doc.close()
        raise Unreadable("PDF is password-protected. Remove the password and re-upload.")
    if doc.page_count == 0:
        doc.close()
        raise Unreadable("PDF has no pages.")
    if doc.page_count > settings.MAX_PDF_PAGES:
        n = doc.page_count
        doc.close()
        raise Unreadable(f"PDF has {n} pages; the limit is {settings.MAX_PDF_PAGES}.")
    return doc


def pdf_page(doc, i: int) -> dict:
    """Process page i (0-based). Native text first; OCR only weak pages or large image regions
    that native text does not already cover (never double-counting overlapping text)."""
    page = doc[i]
    warnings = []
    native = page.get_text("text").strip()
    method, conf, text = "native", None, native
    damaged = _damaged_text(native)
    weak = len(native) < settings.NATIVE_TEXT_MIN_CHARS or _bad_text(native)
    if weak:
        if render_pixels(page.rect, settings.OCR_DPI) > settings.MAX_IMAGE_PIXELS:  # checked BEFORE allocating the bitmap
            raise Unreadable("Rendered page exceeds the image size limit.")
        pix = page.get_pixmap(dpi=settings.OCR_DPI, alpha=False)
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        del pix
        text, conf, w = ocr_image(img)
        warnings += w
        method = "ocr"
        if native and not _bad_text(native):
            text = native + "\n" + text if text.strip() and native not in text else (text or native)
            method = "mixed"
    elif damaged:
        text, n, spent, deadline = _reread_damaged_lines(page)
        method = "mixed"
        warnings.append(f"damaged_text_lines_reread_{n}")
        extra = _ocr_uncovered_images(page, spent, deadline)
        if extra:
            text = text + "\n" + extra[0]
            conf = extra[1]
            warnings.append("ocr_added_image_regions")
    else:
        # Mixed page: OCR only image regions that contain no native text rectangles.
        extra = _ocr_uncovered_images(page)
        if extra:
            text = native + "\n" + extra[0]
            method, conf = "mixed", extra[1]
            warnings.append("ocr_added_image_regions")
    return {"kind": "page", "index": i + 1, "text": text, "method": method, "confidence": conf, "warnings": warnings}


def _is_broken_char(c: str) -> bool:
    cat = unicodedata.category(c)
    return c == "\ufffd" or cat in ("Co", "Cn", "Cs") or (cat == "Cc" and c not in "\n\r\t\f")


def _latin_tokens(t: str) -> list:
    return re.findall(r"[A-Za-z0-9][A-Za-z0-9.,:/\-\u2010]*", t.replace("\u2010", "-"))


def _reread_damaged_lines(page, max_lines=40, max_seconds=60):
    """Keep the native text, but re-read (OCR, English + Bengali) only the lines that contain unmapped glyphs.
    Native lines without damage keep their exact characters (IDs and amounts are more reliable than OCR)."""
    out, reread, spent_px, stop = [], 0, 0, False
    deadline = time.monotonic() + max_seconds
    page_area = page.rect.get_area() or 1
    for block in page.get_text("dict", flags=fitz.TEXTFLAGS_TEXT).get("blocks", []):
        for line in block.get("lines", []):
            txt = "".join(sp["text"] for sp in line["spans"]).strip()
            if not txt:
                continue
            if any(_is_broken_char(c) for c in txt):
                fixed = ""
                if reread < max_lines and not stop and time.monotonic() < deadline:
                    try:
                        r = fitz.Rect(line["bbox"])
                        r = fitz.Rect(r.x0 - 4, r.y0 - 3, r.x1 + 4, r.y1 + 3) & page.rect
                        dpi = 300
                        px = render_pixels(r, dpi)
                        # a text line is small: skip implausible boxes and stop when the page-wide budget is used up
                        if not r.is_empty and r.get_area() <= 0.25 * page_area and spent_px + px <= settings.MAX_IMAGE_PIXELS:
                            spent_px += px
                            pix = page.get_pixmap(dpi=dpi, clip=r, alpha=False)
                            fixed = " ".join(ocr_image(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))[0].split())
                    except Exception:  # includes an OCR timeout: do not keep trying on this page
                        fixed, stop = "", True
                    reread += 1
                stripped = "".join(c for c in txt if not _is_broken_char(c)).strip()
                # accept the OCR line only if it keeps every Latin word/number of the native line unchanged
                txt = fixed if fixed and _latin_tokens(fixed) == _latin_tokens(stripped) else stripped
            if txt:
                out.append(txt)
    return "\n".join(out), reread, spent_px, deadline


def _ocr_uncovered_images(page, spent_px=0, deadline=None, max_regions=10):
    """OCR large image regions not already covered by native text. One allowance per page: at most `max_regions`
    regions, a cumulative pixel budget (shared with any line re-read, via `spent_px`) and a time deadline."""
    deadline = deadline or time.monotonic() + 60
    done_rects = []
    try:
        text_rects = [fitz.Rect(b[:4]) for b in page.get_text("blocks") if b[4].strip()]
        out, confs = [], []
        for info in page.get_image_info():
            r = fitz.Rect(info["bbox"]) & page.rect
            if r.is_empty or r.get_area() < 0.1 * page.rect.get_area():
                continue
            covered = sum((r & t).get_area() for t in text_rects)
            if covered > 0.3 * r.get_area():
                continue  # native text already describes this region
            if len(out) >= max_regions or time.monotonic() >= deadline:
                break
            if any((r & d).get_area() > 0.5 * r.get_area() for d in done_rects):
                continue  # same area already read
            dpi = max(settings.OCR_DPI, 300)  # embedded images are often downscaled
            while dpi > 72 and render_pixels(r, dpi) > settings.MAX_IMAGE_PIXELS:
                dpi = dpi // 2
            if render_pixels(r, dpi) > settings.MAX_IMAGE_PIXELS or spent_px + render_pixels(r, dpi) > settings.MAX_IMAGE_PIXELS:
                continue
            spent_px += render_pixels(r, dpi)
            done_rects.append(r)
            pix = page.get_pixmap(dpi=dpi, clip=r, alpha=False)
            t, c, _ = ocr_image(Image.frombytes("RGB", (pix.width, pix.height), pix.samples))
            if t.strip():
                out.append(t)
                if c is not None:
                    confs.append(c)
        if out:
            return "\n".join(out), (sum(confs) / len(confs) if confs else None)
    except Exception:
        return None
    return None


def render_pixels(rect, dpi) -> int:
    """Pixel count a render of `rect` (PDF points) at `dpi` would allocate."""
    return int(rect.width / 72 * dpi) * int(rect.height / 72 * dpi)


def image_frames(path):
    """Yield one unit per frame of JPG/PNG/TIFF."""
    try:
        img = Image.open(path)
        img.verify()
        img = Image.open(path)
    except Exception as e:
        raise Unreadable(f"Image is corrupt or unreadable: {e}")
    if img.width * img.height > settings.MAX_IMAGE_PIXELS:
        raise Unreadable("Image dimensions exceed the safe limit.")
    n = getattr(img, "n_frames", 1)
    if n > settings.MAX_PDF_PAGES:
        raise Unreadable(f"Image has {n} frames; the limit is {settings.MAX_PDF_PAGES}.")
    return img, n


def image_frame(img, i: int) -> dict:
    img.seek(i)
    if img.width * img.height > settings.MAX_IMAGE_PIXELS:  # each TIFF frame can have its own size
        raise Unreadable("Image frame dimensions exceed the safe limit.")
    frame = img.convert("RGB")
    text, conf, w = ocr_image(frame)
    return {"kind": "page", "index": i + 1, "text": text, "method": "ocr", "confidence": conf, "warnings": w}


# ----------------------------------------------------------------- spreadsheets
def _col(n: int) -> str:
    s = ""
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _check_budget(state, text):
    """Per-workbook cap on cells and characters so a small file cannot expand into huge text."""
    state["cells"] += 1; state["chars"] += len(text)
    if state["cells"] > settings.MAX_WORKBOOK_CELLS or state["chars"] > settings.MAX_WORKBOOK_CHARS:
        raise Unreadable("Workbook is too large to process safely (cell or text budget exceeded).")


def _cellval(v):
    if v is None:
        return None
    if isinstance(v, float):
        return format(Decimal(repr(v)), "f") if v == v else None
    if hasattr(v, "isoformat"):
        return v.isoformat()[:10] if hasattr(v, "hour") and v.hour == 0 and v.minute == 0 else v.isoformat()
    return str(v)


def xlsx_sheets(path):
    """Yield sheet units. Values only (cached results); formulas are never evaluated or executed."""
    import openpyxl
    try:
        fh = open(path, "rb")  # file object: storage paths carry no extension
        wb = openpyxl.load_workbook(fh, read_only=True, data_only=True)
    except Exception as e:
        raise Unreadable(f"Workbook is corrupt or unreadable: {e}")
    budget = {"cells": 0, "chars": 0}
    try:
        for idx, ws in enumerate(wb.worksheets, 1):
            rows, warnings, formula_missing = [], [], 0
            truncated = False
            for r_i, row in enumerate(ws.iter_rows(values_only=False), 1):
                if r_i > settings.MAX_SHEET_ROWS:
                    truncated = True
                    break
                vals = {}
                for c in row:
                    if c.value is None or getattr(c, "column", None) is None:
                        continue
                    vals[f"{_col(c.column)}{c.row}"] = _cellval(c.value)
                    _check_budget(budget, str(vals[f"{_col(c.column)}{c.row}"]))
                if vals:
                    rows.append({"row": r_i, "cells": vals})
            if truncated:
                warnings.append(f"row_limit_{settings.MAX_SHEET_ROWS}_reached")
            yield _sheet_unit(idx, ws.title, rows, warnings)
    finally:
        wb.close(); fh.close()


def xlsx_formula_gaps(path):
    """Map sheet -> count of formula cells without a cached value (cannot be verified)."""
    import openpyxl
    gaps = {}
    fa, fb = open(path, "rb"), open(path, "rb")
    wb_f = openpyxl.load_workbook(fa, read_only=True, data_only=False)
    wb_v = openpyxl.load_workbook(fb, read_only=True, data_only=True)
    try:
        for wsf, wsv in zip(wb_f.worksheets, wb_v.worksheets):
            n = 0
            for rf, rv in zip(wsf.iter_rows(max_row=settings.MAX_SHEET_ROWS), wsv.iter_rows(max_row=settings.MAX_SHEET_ROWS)):
                for cf, cv in zip(rf, rv):
                    if isinstance(cf.value, str) and cf.value.startswith("=") and cv.value is None:
                        n += 1
            if n:
                gaps[wsf.title] = n
    finally:
        wb_f.close(); wb_v.close(); fa.close(); fb.close()
    return gaps


def xls_sheets(path):
    import xlrd
    try:
        wb = xlrd.open_workbook(path, formatting_info=False)
    except Exception as e:
        raise Unreadable(f"Legacy Excel file is corrupt or unreadable: {e}")
    budget = {"cells": 0, "chars": 0}
    for idx, sh in enumerate(wb.sheets(), 1):
        rows, warnings = [], []
        for r in range(min(sh.nrows, settings.MAX_SHEET_ROWS)):
            vals = {}
            for c in range(sh.ncols):
                cell = sh.cell(r, c)
                if cell.ctype in (xlrd.XL_CELL_EMPTY, xlrd.XL_CELL_BLANK):
                    continue
                if cell.ctype == xlrd.XL_CELL_DATE:
                    try:
                        v = xlrd.xldate_as_datetime(cell.value, wb.datemode).date().isoformat()
                    except Exception:
                        v = str(cell.value)
                elif cell.ctype == xlrd.XL_CELL_NUMBER:
                    v = format(Decimal(repr(cell.value)), "f")
                    if v.endswith(".0"):
                        v = v[:-2]
                elif cell.ctype == xlrd.XL_CELL_ERROR:
                    v = None
                else:
                    v = str(cell.value)
                if v is not None:
                    _check_budget(budget, v)
                    vals[f"{_col(c + 1)}{r + 1}"] = v
            if vals:
                rows.append({"row": r + 1, "cells": vals})
        if sh.nrows > settings.MAX_SHEET_ROWS:
            warnings.append(f"row_limit_{settings.MAX_SHEET_ROWS}_reached")
        yield _sheet_unit(idx, sh.name, rows, warnings)


def csv_sheets(path):
    raw = open(path, "rb").read(65536)
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            raw.decode(enc)
            break
        except UnicodeError:
            continue
    else:
        enc = "latin-1"
    sample = raw.decode(enc, errors="replace")
    try:
        dialect = csv.Sniffer().sniff(sample[:8192], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    rows, warnings = [], [f"encoding_{enc}", f"delimiter_{dialect.delimiter!r}"]
    budget = {"cells": 0, "chars": 0}
    csv.field_size_limit(1 << 20)
    with open(path, newline="", encoding=enc, errors="replace") as f:  # streaming
        for r_i, rec in enumerate(csv.reader(f, dialect), 1):
            if r_i > settings.MAX_SHEET_ROWS:
                warnings.append(f"row_limit_{settings.MAX_SHEET_ROWS}_reached")
                break
            vals = {}
            for c, v in enumerate(rec):
                if v.strip() != "":
                    _check_budget(budget, v)
                    vals[f"{_col(c + 1)}{r_i}"] = v
            if vals:
                rows.append({"row": r_i, "cells": vals})
    yield _sheet_unit(1, "CSV", rows, warnings)


def _sheet_unit(idx, name, rows, warnings):
    text_lines = [f"[{name}] row {r['row']}: " + " | ".join(f"{k}={v}" for k, v in r["cells"].items()) for r in rows]
    return {"kind": "sheet", "index": idx, "label": name, "text": "\n".join(text_lines), "method": "table",
            "confidence": None, "warnings": warnings, "data": rows}

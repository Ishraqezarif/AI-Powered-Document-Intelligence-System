"""Normalization helpers. Decimal-only arithmetic; ambiguous values return None rather than guesses."""
import re
from datetime import date
from decimal import Decimal, InvalidOperation

CURRENCY_CODES = {"USD", "EUR", "GBP", "JPY", "CAD", "AUD", "CHF", "CNY", "INR", "BDT", "SGD", "AED", "SEK", "NOK", "DKK",
                  "NZD", "HKD", "MXN", "BRL", "ZAR", "PLN", "TRY", "KRW", "THB", "MYR"}
UNAMBIGUOUS_SYMBOLS = {"€": "EUR", "£": "GBP", "₹": "INR", "৳": "BDT"}  # "$" and "¥" are ambiguous: not mapped


def parse_amount(s):
    """'1,234.56' / '1.234,56' / '(12.00)' / '$ 5' -> Decimal, else None (never guesses ambiguous '1,234')."""
    if s is None:
        return None
    if isinstance(s, (int, float, Decimal)) and not isinstance(s, bool):
        try:
            return Decimal(str(s))
        except InvalidOperation:
            return None
    t = str(s).strip()
    if not t:
        return None
    neg = t.startswith("(") and t.endswith(")") or t.startswith("-") or t.endswith("-")
    t = re.sub(r"[^\d.,]", "", t)
    if not t or not re.search(r"\d", t):
        return None
    if "," in t and "." in t:
        if t.rfind(",") > t.rfind("."):
            t = t.replace(".", "").replace(",", ".")
        else:
            t = t.replace(",", "")
    elif "," in t:
        head, _, tail = t.rpartition(",")
        if len(tail) == 3 and t.count(",") >= 1 and head and "," not in tail:
            t = t.replace(",", "")  # thousands separator (e.g. 1,234 or 12,345,678)
        elif len(tail) in (1, 2) and t.count(",") == 1:
            t = head + "." + tail
        else:
            return None
    elif t.count(".") > 1:
        head, _, tail = t.rpartition(".")
        if len(tail) == 3:
            t = t.replace(".", "")
        else:
            return None
    try:
        d = Decimal(t)
    except InvalidOperation:
        return None
    return -d if neg else d


def fmt_amount(d):
    return None if d is None else format(d, "f")


def normalize_currency(s):
    if not s:
        return None
    t = str(s).strip().upper()
    if t in CURRENCY_CODES:
        return t
    return UNAMBIGUOUS_SYMBOLS.get(str(s).strip())


_MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def parse_date(s):
    """Return ISO date string or None. Numeric dd/mm vs mm/dd that is genuinely ambiguous -> None."""
    if not s:
        return None
    t = str(s).strip()
    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})(?:[T ].*)?", t)
    if m:
        return _iso(int(m[1]), int(m[2]), int(m[3]))
    m = re.fullmatch(r"(\d{1,2})[ \-/.]([A-Za-z]{3,9})[ \-/.,]*(\d{4})", t)
    if m and m[2][:3].lower() in _MONTHS:
        return _iso(int(m[3]), _MONTHS[m[2][:3].lower()], int(m[1]))
    m = re.fullmatch(r"([A-Za-z]{3,9})\.? (\d{1,2}),? (\d{4})", t)
    if m and m[1][:3].lower() in _MONTHS:
        return _iso(int(m[3]), _MONTHS[m[1][:3].lower()], int(m[2]))
    m = re.fullmatch(r"(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})", t)
    if m:
        a, b, y = int(m[1]), int(m[2]), int(m[3])
        if a > 12 >= b:
            return _iso(y, b, a)
        if b > 12 >= a:
            return _iso(y, a, b)
        if a == b:
            return _iso(y, a, b)
        return None  # ambiguous
    return None


def _iso(y, m, d):
    try:
        return date(y, m, d).isoformat()
    except ValueError:
        return None


def norm_invoice_number(s):
    """Case/punctuation-insensitive but preserves digits incl. leading zeros: 'INV-0042' == 'inv 0042' != 'INV-42'."""
    if not s:
        return ""
    return re.sub(r"[^A-Z0-9]", "", str(s).upper())


_SUFFIX = re.compile(r"\b(incorporated|inc|llc|ltd|limited|corp|corporation|co|company|gmbh|plc|pvt|pte|sa|bv)\b\.?", re.I)


def norm_party(s):
    if not s:
        return ""
    t = _SUFFIX.sub(" ", str(s).lower())
    return re.sub(r"[^a-z0-9]+", " ", t).strip()

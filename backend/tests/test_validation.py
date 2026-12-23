from types import SimpleNamespace as NS
from core.validation import check_record


def rec(**kw):
    base = dict(invoice_number="A1", supplier_name="S", customer_name="C", invoice_date="2026-01-01", currency="USD", subtotal="100.00",
                tax="10.00", total="110.00", evidence={}, uncertain_fields=[], original_values={})
    base.update(kw); return NS(**base)


ITEMS = [{"position": 0, "description": "a", "quantity": "4", "unit_price": "15.00", "amount": "60.00", "source_ref": ""},
         {"position": 1, "description": "b", "quantity": "8", "unit_price": "5.00", "amount": "40.00", "source_ref": ""}]
codes = lambda issues: [(i["rule_code"], i["severity"]) for i in issues]


def test_clean_record_has_no_issues():
    assert check_record(rec(), ITEMS) == []


def test_total_mismatch():
    assert ("total_mismatch", "error") in codes(check_record(rec(total="115.00"), ITEMS))


def test_subtotal_vs_lines_mismatch():
    assert ("subtotal_mismatch", "error") in codes(check_record(rec(subtotal="99.00", total="109.00"), ITEMS))


def test_line_arithmetic():
    bad = [dict(ITEMS[0], amount="61.00"), ITEMS[1]]
    c = codes(check_record(rec(subtotal="101.00", total="111.00"), bad))
    assert ("line_amount_mismatch", "error") in c


def test_missing_tax_not_assumed_zero():
    c = codes(check_record(rec(tax=None, total="100.00"), ITEMS))
    assert ("unverifiable_total", "info") in c and ("missing_field", "warning") in c
    assert not any(r == "total_mismatch" for r, _ in c)


def test_required_fields_are_errors():
    c = codes(check_record(rec(invoice_number=None, supplier_name=None, total=None), ITEMS))
    assert c.count(("missing_field", "error")) == 3


def test_invalid_number_and_ambiguous_date():
    c = codes(check_record(rec(total=None, uncertain_fields=["total", "invoice_date"], original_values={"total": "1O0", "invoice_date": "03/04/2026"}, invoice_date=None), ITEMS))
    assert ("invalid_number", "error") in c and ("invalid_date", "warning") in c


def test_tolerance_and_zero_decimal_currency():
    assert check_record(rec(total="110.01"), ITEMS) == []  # within 0.01 tolerance
    assert ("total_mismatch", "error") in codes(check_record(rec(total="110.05"), ITEMS))
    assert check_record(rec(currency="JPY", subtotal="100", tax="10", total="111"), [dict(i, amount=a) for i, a in zip(ITEMS, ("60", "40"))]) == []


def test_tax_inclusive_pricing():
    assert check_record(rec(tax="10.00", total="100.00"), ITEMS, tax_inclusive=True) == []
    assert ("total_mismatch", "error") in codes(check_record(rec(total="110.00"), ITEMS, tax_inclusive=True))


def test_negative_amount_warning():
    assert ("negative_amount", "warning") in codes(check_record(rec(subtotal="-100.00", tax="-10.00", total="-110.00"),
                                                                [dict(i, amount="-" + i["amount"], unit_price="-" + i["unit_price"]) for i in ITEMS]))

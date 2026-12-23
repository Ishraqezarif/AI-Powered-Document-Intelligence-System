from decimal import Decimal
import pytest
from core.pipeline.norm import (norm_invoice_number, norm_party, normalize_currency, parse_amount, parse_date)


@pytest.mark.parametrize("raw,exp", [("1,234.56", "1234.56"), ("1.234,56", "1234.56"), ("$ 12.50", "12.50"), ("(12.00)", "-12.00"),
                                     ("1,234", "1234"), ("12,5", "12.5"), ("110.00 USD", "110.00"), (100, "100")])
def test_parse_amount_ok(raw, exp):
    assert parse_amount(raw) == Decimal(exp)


@pytest.mark.parametrize("raw", [None, "", "abc", "1,2,3,4", "N/A"])
def test_parse_amount_rejects_garbage(raw):
    assert parse_amount(raw) is None


def test_dates_iso_and_ambiguity():
    assert parse_date("2026-03-15") == "2026-03-15"
    assert parse_date("15 Mar 2026") == "2026-03-15"
    assert parse_date("March 15, 2026") == "2026-03-15"
    assert parse_date("15/03/2026") == "2026-03-15"
    assert parse_date("03/15/2026") == "2026-03-15"
    assert parse_date("03/04/2026") is None  # ambiguous dd/mm vs mm/dd must not be guessed
    assert parse_date("2026-02-30") is None


def test_currency_only_when_unambiguous():
    assert normalize_currency("usd") == "USD" and normalize_currency("€") == "EUR"
    assert normalize_currency("$") is None and normalize_currency("bucks") is None


def test_invoice_number_keeps_leading_zeros():
    assert norm_invoice_number("INV-0042") == norm_invoice_number("inv 0042") == "INV0042"
    assert norm_invoice_number("000123") != norm_invoice_number("123")
    assert norm_party("Acme Industrial Supply, Inc.") == norm_party("ACME industrial supply")

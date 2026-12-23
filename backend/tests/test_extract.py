from types import SimpleNamespace as NS
from core.pipeline import extract


def unit(i, text, label="", data=None):
    return NS(index=i, text=text, label=label, data=data)


def test_segmentation_separates_invoices_and_joins_continuations():
    pages = [unit(1, "INVOICE\nInvoice No: A-100\nPage 1 of 2\nitems"), unit(2, "Page 2 of 2\nmore items\nTotal 10"),
             unit(3, "INVOICE\nInvoice No: A-200\nitems")]
    segs = extract.segment_pages(pages)
    assert [[p.index for p in s["pages"]] for s in segs] == [[1, 2], [3]]
    assert not any(s["uncertain"] for s in segs)


def test_segmentation_flags_uncertain_boundary():
    pages = [unit(1, "Invoice No: A-100\n..."), unit(2, "INVOICE\n(no number here)")]
    segs = extract.segment_pages(pages)
    assert any(s["uncertain"] for s in segs)


def test_windows_are_bounded(settings):
    settings.SEGMENT_MAX_PAGES = 3
    pages = [unit(i, "x" * 10) for i in range(1, 9)]
    ws = extract.windows(pages)
    assert all(len(w) <= 3 for w in ws) and ws[1][0].index == ws[0][-1].index  # one-page overlap


def test_grounding_drops_invented_values():
    text = "Invoice No: INV-1 Supplier: Acme Ltd Total: 110.00 USD Date 2026-03-15"
    rec = {"invoice_number": "INV-1", "supplier_name": "Acme Ltd", "customer_name": "Made Up Corp", "total": "110.00", "tax": "10.00",
           "subtotal": "100.00", "currency": "USD", "invoice_date": "2026-03-15", "line_items": [{"description": "Ghost item", "quantity": "1", "unit_price": "9.99", "amount": "9.99"}]}
    out, dropped = extract.ground(rec, text)
    assert out["customer_name"] is None and out["tax"] is None and out["subtotal"] is None
    assert out["total"] == "110.00" and out["supplier_name"] == "Acme Ltd" and out["line_items"] == []
    assert {"customer_name", "tax", "subtotal"} <= set(dropped)


def test_merge_overlap_dedupes_items_and_keeps_conflicts_visible():
    it = {"description": "Bolt", "quantity": "2", "unit_price": "1.00", "amount": "2.00"}
    a = {"invoice_number": "X-1", "total": "10.00", "line_items": [it], "evidence": {}, "uncertain_fields": []}
    b = {"invoice_number": "X-1", "total": "12.00", "line_items": [it, dict(it, description="Nut")], "evidence": {}, "uncertain_fields": []}
    out = extract.merge_overlap([a, b])
    assert len(out) == 1 and len(out[0]["line_items"]) == 2 and "total" in out[0]["uncertain_fields"]


def test_separate_invoice_numbers_stay_separate():
    a = {"invoice_number": "X-1", "line_items": []}; b = {"invoice_number": "X-2", "line_items": []}
    assert len(extract.merge_overlap([a, b])) == 2


def sheet(rows, label="S"):
    return unit(1, "", label, [{"row": i + 1, "cells": {f"{chr(65 + j)}{i + 1}": v for j, v in enumerate(r) if v is not None}} for i, r in enumerate(rows)])


def test_sheet_grouping_keeps_invoices_apart_regression_for_late_binding():
    hdr = ["Invoice Number", "Supplier", "Description", "Qty", "Unit Price", "Line Total", "Subtotal", "Tax", "Invoice Total"]
    rows = [hdr, ["000123", "Acme", "A", "1", "5.00", "5.00", "5.00", "0.50", "5.50"], ["000124", "Beta", "B", "2", "3.00", "6.00", "6.00", "0.60", "6.60"],
            ["000124", "Beta", "C", "1", "1.00", "1.00", "6.00", "0.60", "6.60"]]
    recs, ok = extract.extract_from_sheet(sheet(rows))
    assert ok and [r["invoice_number"] for r in recs] == ["000123", "000124"]
    assert recs[0]["supplier_name"] == "Acme" and recs[1]["supplier_name"] == "Beta"
    assert recs[0]["total"] == "5.50" and recs[1]["total"] == "6.60" and len(recs[1]["line_items"]) == 2
    assert recs[1]["evidence"]["total"]["ref"] == "S!I3"


def test_sheet_with_unknown_layout_is_not_guessed():
    recs, ok = extract.extract_from_sheet(sheet([["foo", "bar"], ["1", "2"]]))
    assert not ok and recs == []


def test_sheet_header_not_in_first_row_and_conflicting_group_values():
    rows = [["Company report"], [], ["Invoice No", "Date", "Vendor", "Total"], ["P1", "2026-01-01", "V", "10.00"], ["P1", "2026-01-01", "V", "11.00"]]
    recs, ok = extract.extract_from_sheet(sheet(rows))
    assert ok and recs[0]["invoice_number"] == "P1" and "total" in recs[0]["uncertain_fields"]


def test_build_record_keeps_original_and_marks_ambiguity():
    v = extract.build_record({"invoice_number": "1", "invoice_date": "03/04/2026", "total": "1,234.50", "currency": "$", "tax": "abc",
                              "line_items": [], "evidence": {}}, "fixture", {})
    assert v["invoice_date"] is None and v["currency"] is None and v["total"] == "1234.50" and v["tax"] is None
    assert {"invoice_date", "currency", "tax"} <= set(v["uncertain_fields"]) and v["original_values"]["total"] == "1,234.50"

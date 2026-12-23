"""Synthetic fixture generator. Writes files to fixtures/files and independent ground-truth labels to fixtures/labels.
Labels are authored here from the generating data, never read from the pipeline output.
Usage: python fixtures/generate.py [--out fixtures] [--seed 7]"""
import argparse
import csv
import io
import json
import random
from decimal import Decimal
from pathlib import Path

import fitz
import openpyxl
from PIL import Image, ImageFilter
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

SUPPLIERS = ["Acme Industrial Supply", "Brightwave Logistics", "Cedar & Pine Furnishings", "Delta Office Partners",
             "Evergreen Foods Ltd", "Fjord Tech Components", "Granite Peak Services", "Harbor Lane Printing"]
CUSTOMERS = ["Northwind Traders", "Contoso Retail", "Globex Corporation", "Initech Solutions", "Umbrella Trading"]
ITEMS = ["Steel bracket", "Cable tie pack", "Office chair", "Printer toner", "Consulting hour", "Freight charge",
         "LED panel", "Packing crate", "Maintenance visit", "Safety gloves"]
q = lambda d: d.quantize(Decimal("0.01"))


def make_invoice(rng, number, supplier=None, customer=None, currency="USD", n_items=None, date=None, tax_rate="0.10"):
    n_items = n_items or rng.randint(2, 5)
    items = []
    for _ in range(n_items):
        qty = rng.randint(1, 12)
        price = q(Decimal(rng.randint(500, 25000)) / 100)
        items.append({"description": rng.choice(ITEMS) + f" #{rng.randint(10, 99)}", "quantity": str(qty),
                      "unit_price": str(price), "amount": str(q(price * qty))})
    sub = sum(Decimal(i["amount"]) for i in items)
    tax = q(sub * Decimal(tax_rate))
    return {"invoice_number": number, "invoice_date": date or f"2026-{rng.randint(1, 12):02d}-{rng.randint(1, 28):02d}",
            "supplier_name": supplier or rng.choice(SUPPLIERS), "customer_name": customer or rng.choice(CUSTOMERS),
            "subtotal": str(q(sub)), "tax": str(tax), "total": str(q(sub + tax)), "currency": currency, "line_items": items}


def draw_invoice(c, inv, y0=800, label="INVOICE"):
    c.setFont("Helvetica-Bold", 20); c.drawString(50, y0, label)
    c.setFont("Helvetica", 10)
    c.drawString(50, y0 - 25, f"Invoice No: {inv['invoice_number']}")
    c.drawString(50, y0 - 40, f"Invoice Date: {inv['invoice_date']}")
    c.drawString(300, y0 - 25, f"Supplier: {inv['supplier_name']}")
    c.drawString(300, y0 - 40, f"Bill To: {inv['customer_name']}")
    y = y0 - 80
    c.setFont("Helvetica-Bold", 10)
    for x, h in zip((50, 280, 340, 430), ("Description", "Qty", "Unit Price", "Amount")):
        c.drawString(x, y, h)
    c.setFont("Helvetica", 10)
    for it in inv["line_items"]:
        y -= 16
        c.drawString(50, y, it["description"]); c.drawString(280, y, it["quantity"])
        c.drawString(340, y, it["unit_price"]); c.drawString(430, y, it["amount"])
    y -= 30
    for lbl, key in (("Subtotal", "subtotal"), ("Tax", "tax"), ("Total", "total")):
        if inv.get(key) is not None:
            c.drawString(340, y, f"{lbl}:"); c.drawString(430, y, f"{inv[key]} {inv['currency']}" if key == "total" else inv[key])
        y -= 16


def pdf_digital(path, invoices):
    c = canvas.Canvas(str(path), pagesize=A4)
    for inv in invoices:
        draw_invoice(c, inv); c.showPage()
    c.save()


def pdf_to_png(pdf, page=0, dpi=150):
    d = fitz.open(str(pdf)); pix = d[page].get_pixmap(dpi=dpi, alpha=False)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def degrade(img, rng, rotate=0.0, blur=0.0, noise=0):
    if rotate:
        img = img.rotate(rotate, expand=True, fillcolor=(255, 255, 255))
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    if noise:
        px = img.load()
        for _ in range(noise):
            x, y = rng.randrange(img.width), rng.randrange(img.height)
            v = rng.randint(0, 255); px[x, y] = (v, v, v)
    return img


def label(inv):
    return {k: inv[k] for k in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency", "line_items")}


def xlsx_file(path, invoices, sheet="Invoices", total_override=None):
    wb = openpyxl.Workbook(); ws = wb.active; ws.title = sheet
    ws.append(["Invoice Number", "Invoice Date", "Supplier", "Customer", "Description", "Qty", "Unit Price", "Line Total", "Subtotal", "Tax", "Invoice Total", "Currency"])
    for inv in invoices:
        for it in inv["line_items"]:
            ws.append([inv["invoice_number"], inv["invoice_date"], inv["supplier_name"], inv["customer_name"], it["description"],
                       it["quantity"], it["unit_price"], it["amount"], inv["subtotal"], inv["tax"],
                       (total_override or {}).get(inv["invoice_number"], inv["total"]), inv["currency"]])
    wb.create_sheet("Notes").append(["Synthetic fixture", "no invoices on this sheet"])
    wb.save(path)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="fixtures"); ap.add_argument("--seed", type=int, default=7)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    out = Path(a.out); fdir, ldir = out / "files", out / "labels"
    fdir.mkdir(parents=True, exist_ok=True); ldir.mkdir(parents=True, exist_ok=True)
    labels = {}

    # --- acceptance scenario: INV-0042 Acme 100.00 + 10.00 = 110.00 USD
    inv = {"invoice_number": "INV-0042", "invoice_date": "2026-03-15", "supplier_name": "Acme Industrial Supply",
           "customer_name": "Northwind Traders", "subtotal": "100.00", "tax": "10.00", "total": "110.00", "currency": "USD",
           "line_items": [{"description": "Steel bracket #12", "quantity": "4", "unit_price": "15.00", "amount": "60.00"},
                          {"description": "Cable tie pack #33", "quantity": "8", "unit_price": "5.00", "amount": "40.00"}]}
    pdf_digital(fdir / "acme_inv0042_a.pdf", [inv]); pdf_digital(fdir / "acme_inv0042_b.pdf", [inv])
    labels["acme_inv0042_a.pdf"] = [label(inv)]; labels["acme_inv0042_b.pdf"] = [label(inv)]
    xlsx_file(fdir / "acme_inv0042_excel_mismatch.xlsx", [inv], total_override={"INV-0042": "115.00"})
    labels["acme_inv0042_excel_mismatch.xlsx"] = [{**label(inv), "total": "115.00"}]
    other = {**inv, "supplier_name": "Zenith Unrelated Corp", "customer_name": "Contoso Retail"}
    pdf_digital(fdir / "unrelated_inv0042.pdf", [other]); labels["unrelated_inv0042.pdf"] = [label(other)]

    # --- scanned variants
    img = pdf_to_png(fdir / "acme_inv0042_a.pdf", dpi=200)
    degrade(img, rng).save(fdir / "acme_inv0042_scan_clean.png"); labels["acme_inv0042_scan_clean.png"] = [label(inv)]
    degrade(img, rng, rotate=2.0, blur=1.2, noise=4000).save(fdir / "acme_inv0042_scan_poor.jpg", quality=55)
    labels["acme_inv0042_scan_poor.jpg"] = [label(inv)]

    # --- multi-invoice PDF + two-page continuation
    multi = [make_invoice(rng, f"MI-{n:04d}") for n in (101, 102, 103)]
    pdf_digital(fdir / "multi_invoice.pdf", multi); labels["multi_invoice.pdf"] = [label(i) for i in multi]

    # --- bad arithmetic (total wrong) and missing tax
    bad = make_invoice(rng, "BAD-0001"); bad["total"] = str(q(Decimal(bad["total"]) + Decimal("12.50")))
    pdf_digital(fdir / "bad_total.pdf", [bad]); labels["bad_total.pdf"] = [label(bad)]
    notax = make_invoice(rng, "NT-0001"); notax["tax"] = None
    pdf_digital(fdir / "missing_tax.pdf", [notax]); labels["missing_tax.pdf"] = [label(notax)]

    # --- spreadsheets: xlsx (multi-sheet, leading zero), csv ; xls produced separately if available
    sheet_inv = [make_invoice(rng, "000123"), make_invoice(rng, "000124")]
    xlsx_file(fdir / "sheet_multi.xlsx", sheet_inv); labels["sheet_multi.xlsx"] = [label(i) for i in sheet_inv]
    with open(fdir / "invoices_semicolon.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["Invoice No", "Date", "Vendor", "Client", "Item", "Qty", "Price", "Amount", "Subtotal", "Tax", "Total", "Currency"])
        for inv2 in sheet_inv:
            for it in inv2["line_items"]:
                w.writerow([inv2["invoice_number"], inv2["invoice_date"], inv2["supplier_name"], inv2["customer_name"], it["description"],
                            it["quantity"], it["unit_price"], it["amount"], inv2["subtotal"], inv2["tax"], inv2["total"], inv2["currency"]])
    labels["invoices_semicolon.csv"] = [label(i) for i in sheet_inv]

    # --- failure files
    (fdir / "corrupt.pdf").write_bytes(b"%PDF-1.7\nthis is not a real pdf\n%%EOF")
    (fdir / "fake_image.png").write_bytes(b"not an image at all")
    (fdir / "wrong_ext.pdf").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    (ldir / "labels.json").write_text(json.dumps(labels, indent=2))
    print(f"wrote {len(list(fdir.iterdir()))} files and {len(labels)} labels to {out}")


if __name__ == "__main__":
    main()

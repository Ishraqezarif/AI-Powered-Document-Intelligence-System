"""Builds the held-out synthetic evaluation set (dataset id eval-v1, seed 101).
Different seed, suppliers and layouts from the development fixtures in fixtures/. Labels are written from the
generating data, never from pipeline output.   Usage: python AI/evaluation/make_dataset.py [--out AI/evaluation/dataset]"""
import argparse
import csv
import json
import random
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent.parent / "fixtures"))
import generate as g  # noqa: E402
from reportlab.lib.pagesizes import A4, letter  # noqa: E402
from reportlab.pdfgen import canvas  # noqa: E402

g.SUPPLIERS[:] = ["Maple Ridge Hardware", "Quartz Analytics GmbH", "Riverbend Catering", "Summit Safety Supplies",
                  "Tidewater Marine Parts", "Uplift Staffing Co", "Violet Hill Stationers", "Westgate Cleaning Services"]
g.CUSTOMERS[:] = ["Aster Holdings", "Bluebird Clinics", "Copperline Studios", "Dunmore Estates"]


def draw_receipt(c, inv):
    """A different layout: centred header, 'Receipt No', 'Merchant', 'TOTAL DUE', items as 'desc  qty x price  amount'."""
    c.setFont("Courier-Bold", 14); c.drawCentredString(300, 780, inv["supplier_name"].upper())
    c.setFont("Courier", 9)
    c.drawCentredString(300, 765, "RECEIPT")
    c.drawString(60, 740, f"Receipt No. {inv['invoice_number']}    Date {inv['invoice_date']}")
    y = 715
    for it in inv["line_items"]:
        c.drawString(60, y, f"{it['description'][:30]:30s} {it['quantity']:>3s} x {it['unit_price']:>8s}   {it['amount']:>9s}"); y -= 14
    y -= 8
    if inv.get("subtotal"): c.drawString(60, y, f"Subtotal {inv['subtotal']:>40s}"); y -= 14
    if inv.get("tax"): c.drawString(60, y, f"Sales tax {inv['tax']:>39s}"); y -= 14
    c.setFont("Courier-Bold", 10); c.drawString(60, y, f"TOTAL DUE {inv['total']:>38s} {inv['currency']}")


def pdf_receipts(path, invs):
    c = canvas.Canvas(str(path), pagesize=letter)
    for i in invs: draw_receipt(c, i); c.showPage()
    c.save()


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", default="AI/evaluation/dataset"); ap.add_argument("--seed", type=int, default=101)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    out = Path(a.out); fdir = out / "files"; fdir.mkdir(parents=True, exist_ok=True)
    labels, kind = {}, {}

    def add(name, invs, k):
        labels[name] = [g.label(i) for i in invs]; kind[name] = k

    n = 0
    def nxt(prefix="E"):
        nonlocal n; n += 1; return f"{prefix}-{rng.randint(1000, 9999)}{n}"

    for i in range(10):  # digital invoices, mixed currencies
        inv = g.make_invoice(rng, nxt("EV"), currency=rng.choice(["USD", "EUR", "GBP", "USD"]))
        g.pdf_digital(fdir / f"digital_{i+1:02d}.pdf", [inv]); add(f"digital_{i+1:02d}.pdf", [inv], "digital")
    for i in range(5):  # receipt layout, no customer, no unit-price column semantics changed
        inv = g.make_invoice(rng, nxt("RC"), n_items=rng.randint(2, 4)); inv["customer_name"] = None
        pdf_receipts(fdir / f"receipt_{i+1:02d}.pdf", [inv]); add(f"receipt_{i+1:02d}.pdf", [inv], "receipt_layout")
    for i in range(3):  # several invoices in one pdf
        invs = [g.make_invoice(rng, nxt("MP")) for _ in range(rng.randint(2, 3))]
        g.pdf_digital(fdir / f"multi_{i+1:02d}.pdf", invs); add(f"multi_{i+1:02d}.pdf", invs, "multi_invoice")
    base = g.make_invoice(rng, nxt("SC"))
    for i, (ext, kw) in enumerate([("png", {}), ("png", {"rotate": 1.5}), ("jpg", {"blur": 1.0, "noise": 3000}),
                                    ("tiff", {}), ("jpg", {"rotate": -2.0, "blur": 1.2, "noise": 4000}), ("png", {"blur": 0.8})]):
        inv = base if i == 0 else g.make_invoice(rng, nxt("SC"))
        g.pdf_digital(out / "_tmp.pdf", [inv])
        im = g.degrade(g.pdf_to_png(out / "_tmp.pdf", dpi=200), rng, **kw)
        name = f"scan_{i+1:02d}.{ext}"
        im.save(fdir / name, **({"quality": 55} if ext == "jpg" else {}))
        add(name, [inv], "scan_clean" if not kw else "scan_degraded")
    (out / "_tmp.pdf").unlink()
    m1 = g.make_invoice(rng, nxt("MV")); m1["tax"] = None   # missing tax
    m2 = g.make_invoice(rng, nxt("MV")); m2["customer_name"] = None
    m3 = g.make_invoice(rng, nxt("MV")); m3["invoice_date"] = None
    for i, inv in enumerate((m1, m2, m3)):
        g.pdf_digital(fdir / f"missing_{i+1}.pdf", [inv]); add(f"missing_{i+1}.pdf", [inv], "missing_value")
    for i in range(2):  # arithmetic that does not add up
        inv = g.make_invoice(rng, nxt("AR")); inv["total"] = str(g.q(Decimal(inv["total"]) + Decimal(rng.choice(["7.50", "20.00"]))))
        g.pdf_digital(fdir / f"bad_arith_{i+1}.pdf", [inv]); add(f"bad_arith_{i+1}.pdf", [inv], "bad_arithmetic")
    sh = [g.make_invoice(rng, nxt("XL")) for _ in range(3)]
    g.xlsx_file(fdir / "sheet_a.xlsx", sh); add("sheet_a.xlsx", sh, "spreadsheet")
    sh2 = [g.make_invoice(rng, nxt("CS")) for _ in range(2)]
    with open(fdir / "sheet_b.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["Invoice No", "Date", "Vendor", "Client", "Item", "Qty", "Price", "Amount", "Subtotal", "Tax", "Total", "Currency"])
        for i2 in sh2:
            for it in i2["line_items"]:
                w.writerow([i2["invoice_number"], i2["invoice_date"], i2["supplier_name"], i2["customer_name"], it["description"],
                            it["quantity"], it["unit_price"], it["amount"], i2["subtotal"], i2["tax"], i2["total"], i2["currency"]])
    add("sheet_b.csv", sh2, "spreadsheet")
    # exact duplicate of an existing file (detected by checksum, excluded from accuracy)
    (fdir / "dup_of_digital_01.pdf").write_bytes((fdir / "digital_01.pdf").read_bytes())
    kind["dup_of_digital_01.pdf"] = "exact_duplicate"
    # invalid files (tested separately)
    (fdir / "invalid_corrupt.pdf").write_bytes(b"%PDF-1.7\nnot a real pdf\n%%EOF"); kind["invalid_corrupt.pdf"] = "invalid"
    (fdir / "invalid_fake.png").write_bytes(b"plain text pretending to be an image"); kind["invalid_fake.png"] = "invalid"
    (fdir / "invalid_ext.pdf").write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64); kind["invalid_ext.pdf"] = "invalid"
    (out / "labels.json").write_text(json.dumps({"dataset_id": "eval-v1", "seed": a.seed, "labels": labels, "kind": kind}, indent=1))
    print(f"eval-v1: {len(kind)} files ({len(labels)} labelled) -> {out}")


if __name__ == "__main__":
    main()

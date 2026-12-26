import io
from types import SimpleNamespace as NS
import fitz
import pytest
from PIL import Image
from core.pipeline import readers
from .conftest import needs_fx

pytestmark = needs_fx


def test_digital_pdf_native_text(fx):
    doc = readers.pdf_open(fx / "acme_inv0042_a.pdf")
    u = readers.pdf_page(doc, 0)
    assert u["method"] == "native" and "INV-0042" in u["text"] and "110.00" in u["text"]


def test_ocr_clean_scan_reads_amounts_exactly(fx):
    from core.pipeline.ocr import ocr_image
    text, conf, _ = ocr_image(Image.open(fx / "acme_inv0042_scan_clean.png"))
    for tok in ("INV-0042", "15.00", "100.00", "10.00", "110.00"):
        assert tok in text, f"{tok!r} missing from OCR text"
    assert conf and conf > 0.8


def test_ocr_degraded_scan_reads_key_amounts(fx):
    from core.pipeline.ocr import ocr_image
    text, conf, warns = ocr_image(Image.open(fx / "acme_inv0042_scan_poor.jpg"))
    for tok in ("INV-0042", "100.00", "110.00"):
        assert tok in text
    assert any(w.startswith("deskewed") for w in warns)


def test_scanned_pdf_page_uses_ocr(fx, tmp_path):
    img = Image.open(fx / "acme_inv0042_scan_clean.png").convert("RGB")
    p = tmp_path / "scan.pdf"
    d = fitz.open(); pg = d.new_page(width=img.width, height=img.height)
    buf = io.BytesIO(); img.save(buf, "PNG"); pg.insert_image(pg.rect, stream=buf.getvalue()); d.save(p); d.close()
    doc = readers.pdf_open(p)
    u = readers.pdf_page(doc, 0)
    assert u["method"] == "ocr" and "110.00" in u["text"]


def test_mixed_pdf_ocrs_only_uncovered_image_region(fx, tmp_path):
    img = Image.open(fx / "acme_inv0042_scan_clean.png").convert("RGB")
    p = tmp_path / "mixed.pdf"
    d = fitz.open(); pg = d.new_page()
    pg.insert_text((50, 60), "Native header: Purchase order PO-7788 for the supplier account review (native layer)", fontsize=11)
    pg.insert_text((50, 80), "This line is selectable text and must not be OCR'd twice by the pipeline at all.", fontsize=11)
    buf = io.BytesIO(); img.save(buf, "PNG"); pg.insert_image(fitz.Rect(40, 120, 555, 560), stream=buf.getvalue()); d.save(p); d.close()
    u = readers.pdf_page(readers.pdf_open(p), 0)
    assert u["method"] == "mixed" and "PO-7788" in u["text"] and "110.00" in u["text"]
    assert u["text"].count("PO-7788") == 1


def test_multiframe_tiff(tmp_path, fx):
    a, b = Image.open(fx / "acme_inv0042_scan_clean.png").convert("RGB"), Image.open(fx / "acme_inv0042_scan_poor.jpg").convert("RGB")
    p = tmp_path / "m.tiff"; a.save(p, save_all=True, append_images=[b])
    img, n = readers.image_frames(p)
    assert n == 2
    assert "110.00" in readers.image_frame(img, 0)["text"] and readers.image_frame(img, 1)["index"] == 2


def test_corrupt_and_encrypted_pdf(fx, tmp_path):
    with pytest.raises(readers.Unreadable, match="corrupt"):
        readers.pdf_open(fx / "corrupt.pdf")
    p = tmp_path / "enc.pdf"; d = fitz.open(); d.new_page().insert_text((50, 50), "secret")
    d.save(p, encryption=fitz.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw"); d.close()
    with pytest.raises(readers.Unreadable, match="password"):
        readers.pdf_open(p)


def test_pdf_page_limit(fx, settings):
    settings.MAX_PDF_PAGES = 0
    with pytest.raises(readers.Unreadable, match="limit"):
        readers.pdf_open(fx / "multi_invoice.pdf")


def test_image_corrupt_and_oversize(fx, tmp_path, settings):
    with pytest.raises(readers.Unreadable, match="corrupt"):
        readers.image_frames(fx / "fake_image.png")
    settings.MAX_IMAGE_PIXELS = 100
    with pytest.raises(readers.Unreadable):
        readers.image_frames(fx / "acme_inv0042_scan_clean.png")


def test_xlsx_all_sheets_and_leading_zeros(fx):
    sheets = list(readers.xlsx_sheets(fx / "sheet_multi.xlsx"))
    assert [s["label"] for s in sheets] == ["Invoices", "Notes"]
    first = sheets[0]["data"][1]["cells"]
    assert first["A2"] == "000123" and first["K2"]  # identifier stays a string
    assert sheets[0]["method"] == "table"


def test_formulas_are_not_evaluated(tmp_path):
    import openpyxl
    wb = openpyxl.Workbook(); ws = wb.active; ws.append(["a", "b"]); ws.append([1, "=1+1"]); p = tmp_path / "f.xlsx"; wb.save(p)
    s = list(readers.xlsx_sheets(p))[0]
    assert "B2" not in s["data"][1]["cells"]  # no cached result -> value not invented
    assert readers.xlsx_formula_gaps(p) == {"Sheet": 1}


def test_xls_legacy_format(tmp_path):
    import xlwt
    wb = xlwt.Workbook(); ws = wb.add_sheet("Old"); ws.write(0, 0, "Invoice Number"); ws.write(1, 0, "000777"); ws.write(1, 1, 12.5)
    wb.add_sheet("Second").write(0, 0, "x"); p = tmp_path / "o.xls"; wb.save(p)
    sheets = list(readers.xls_sheets(p))
    assert [s["label"] for s in sheets] == ["Old", "Second"]
    assert sheets[0]["data"][1]["cells"] == {"A2": "000777", "B2": "12.5"}


def test_csv_delimiters_quotes_and_encoding(tmp_path):
    p = tmp_path / "a.csv"; p.write_bytes('Invoice No;Vendor;Total\n"0042";"Müller; GmbH";"1.234,50"\n'.encode("cp1252"))
    s = list(readers.csv_sheets(p))[0]
    assert s["data"][1]["cells"] == {"A2": "0042", "B2": "Müller; GmbH", "C2": "1.234,50"}
    p.write_text('a,b\n"x, y",2\n', encoding="utf-8-sig"); s = list(readers.csv_sheets(p))[0]
    assert s["data"][1]["cells"]["A2"] == "x, y"


def test_row_limit_is_reported(tmp_path, settings):
    settings.MAX_SHEET_ROWS = 3
    p = tmp_path / "big.csv"; p.write_text("a\n" + "\n".join(str(i) for i in range(10)))
    s = list(readers.csv_sheets(p))[0]
    assert any("row_limit" in w for w in s["warnings"]) and len(s["data"]) == 3


def test_corrupt_workbooks(tmp_path):
    p = tmp_path / "bad.xlsx"; p.write_bytes(b"PK\x03\x04nope")
    with pytest.raises(readers.Unreadable):
        list(readers.xlsx_sheets(p))
    p = tmp_path / "bad.xls"; p.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1garbage")
    with pytest.raises(readers.Unreadable):
        list(readers.xls_sheets(p))


def test_damaged_text_layer_is_detected_and_cleaned():
    from core.pipeline import readers
    assert not readers._damaged_text("Total Fare BDT 640.00")
    assert readers._damaged_text("Total \x00\x00 BDT 640.00")
    assert readers._damaged_text("fare \ufffd\ufffd 600")
    assert readers._latin_tokens("PNR Number (\u09aa\u09bf) 6B2F23632EE6A") == ["PNR", "Number", "6B2F23632EE6A"]

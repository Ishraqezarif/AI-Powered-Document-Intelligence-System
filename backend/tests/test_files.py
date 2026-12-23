import io, zipfile
import pytest
from core.pipeline import files


def test_signature_must_match_extension():
    assert files.sniff(b"%PDF-1.7 x", "a.pdf") == "pdf"
    with pytest.raises(files.Rejected, match="content is PNG"):
        files.sniff(b"\x89PNG\r\n\x1a\n", "a.pdf")
    with pytest.raises(files.Rejected):
        files.sniff(b"MZ\x90\x00", "a.exe")
    with pytest.raises(files.Rejected):
        files.sniff(b"hello", "a.docx")


def test_store_stream_checksum_and_private_key(settings):
    key, sha, size, kind = files.store_stream([b"%PDF-1.4\n", b"abc"], "x.pdf")
    assert size == 12 and kind == "pdf" and len(sha) == 64
    assert files.storage_path(key).exists() and "/" not in key


def test_empty_and_oversize_rejected(settings):
    with pytest.raises(files.Rejected):
        files.store_stream([b""], "x.pdf")
    settings.MAX_UPLOAD_BYTES = 10
    with pytest.raises(files.Rejected, match="exceeds"):
        files.store_stream([b"%PDF-1.4\n" + b"x" * 50], "x.pdf")


def test_unsafe_storage_key():
    for bad in ("../x", "a/b", "", "a\\b"):
        with pytest.raises(ValueError):
            files.storage_path(bad)


def _zip(entries):
    b = io.BytesIO()
    with zipfile.ZipFile(b, "w", zipfile.ZIP_DEFLATED) as z:
        for n, d in entries.items():
            z.writestr(n, d)
    return b.getvalue()


def test_zip_bomb_macro_and_non_workbook_rejected(tmp_path, settings):
    p = tmp_path / "t.xlsx"
    p.write_bytes(_zip({"xl/workbook.xml": b"<x/>", "xl/big.xml": b"0" * 50_000_000}))
    with pytest.raises(files.Rejected, match="compression ratio"):
        files.check_zip(p)
    p.write_bytes(_zip({"xl/workbook.xml": b"<x/>", "xl/vbaProject.bin": b"x"}))
    with pytest.raises(files.Rejected, match="Macro"):
        files.check_zip(p)
    p.write_bytes(_zip({"hello.txt": b"hi"}))
    with pytest.raises(files.Rejected, match="not an Excel"):
        files.check_zip(p)
    p.write_bytes(b"PK\x03\x04garbage")
    with pytest.raises(files.Rejected, match="corrupt"):
        files.check_zip(p)

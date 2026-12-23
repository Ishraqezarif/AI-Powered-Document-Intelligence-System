"""Upload intake: content-signature sniffing, streaming storage, archive-bomb checks."""
import hashlib
import io
import os
import uuid
import zipfile
from pathlib import Path

from django.conf import settings

ALLOWED = {"pdf", "jpg", "png", "tiff", "xlsx", "xls", "csv"}
EXT_TO_TYPE = {".pdf": "pdf", ".jpg": "jpg", ".jpeg": "jpg", ".png": "png", ".tif": "tiff", ".tiff": "tiff",
               ".xlsx": "xlsx", ".xls": "xls", ".csv": "csv"}


class Rejected(Exception):
    """Raised with an actionable user-facing message."""


def storage_path(key: str) -> Path:
    if not key or "/" in key or "\\" in key or ".." in key:
        raise ValueError("unsafe storage key")
    return Path(settings.STORAGE_ROOT) / key[:2] / key


def sniff(head: bytes, filename: str) -> str:
    """Detect type from content signature; the extension must agree with the content."""
    ext = EXT_TO_TYPE.get(os.path.splitext(filename.lower())[1])
    if head.startswith(b"%PDF-"):
        kind = "pdf"
    elif head.startswith(b"\xff\xd8\xff"):
        kind = "jpg"
    elif head.startswith(b"\x89PNG\r\n\x1a\n"):
        kind = "png"
    elif head[:4] in (b"II*\x00", b"MM\x00*"):
        kind = "tiff"
    elif head.startswith(b"PK\x03\x04"):
        kind = "xlsx"  # verified further in check_zip
    elif head.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        kind = "xls"
    elif ext == "csv" and b"\x00" not in head[:4096]:
        kind = "csv"
    else:
        raise Rejected("Unsupported or unrecognized file type. Accepted: PDF, JPG, PNG, TIFF, XLSX, XLS, CSV.")
    if ext is None:
        raise Rejected("Unsupported file extension. Accepted: .pdf .jpg .jpeg .png .tif .tiff .xlsx .xls .csv")
    if ext != kind:
        raise Rejected(f"File content is {kind.upper()} but the extension says {ext.upper().lstrip('.')}. Rename or re-export the file.")
    return kind


def store_stream(chunks, filename: str):
    """Stream to private storage computing sha256/size. Returns (key, sha256, size, kind)."""
    key = uuid.uuid4().hex
    path = storage_path(key)
    path.parent.mkdir(parents=True, exist_ok=True)
    h = hashlib.sha256()
    size = 0
    head = b""
    try:
        with open(path, "wb") as out:
            for c in chunks:
                if not head:
                    head = bytes(c[:4096])
                    kind = sniff(head, filename)
                size += len(c)
                if size > settings.MAX_UPLOAD_BYTES:
                    raise Rejected(f"File exceeds the {settings.MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit.")
                h.update(c)
                out.write(c)
        if size == 0:
            raise Rejected("File is empty.")
        if kind == "xlsx":
            check_zip(path)
        if kind == "csv" and size > 0 and b"\x00" in head:
            raise Rejected("CSV appears to be binary.")
        os.chmod(path, 0o600)
        return key, h.hexdigest(), size, kind
    except BaseException:
        path.unlink(missing_ok=True)
        raise


def check_zip(path: Path):
    """Reject non-xlsx zips, zip bombs and macro-enabled content."""
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            names = {i.filename for i in infos}
            if "xl/workbook.xml" not in names:
                raise Rejected("ZIP archive is not an Excel workbook.")
            total = sum(i.file_size for i in infos)
            comp = max(1, sum(i.compress_size for i in infos))
            if total > settings.MAX_UNCOMPRESSED_MB * 1024 * 1024 or total / comp > settings.MAX_ZIP_RATIO:
                raise Rejected("Workbook rejected: decompressed size or compression ratio exceeds safe limits.")
            if "xl/vbaProject.bin" in names:
                raise Rejected("Macro-enabled workbooks are not accepted. Save as plain .xlsx.")
    except zipfile.BadZipFile:
        raise Rejected("Workbook is corrupt (invalid ZIP structure).")

"""Image preprocessing and Tesseract OCR."""
import io
import logging

import cv2
import numpy as np
import pytesseract
from django.conf import settings
from PIL import Image, ImageOps

log = logging.getLogger(__name__)


def preprocess(img: Image.Image):
    """Return (grayscale PIL image, warnings). Measured on the fixtures: Tesseract reads digits best on plain grayscale;
    binarisation and unreliable deskew corrupted amounts (15.00 -> 45.00), so only low-risk steps are applied:
    EXIF orientation, upscale of tiny images, projection-profile deskew (only when it measurably improves line
    alignment), and a median filter when salt-and-pepper noise is detected."""
    warnings = []
    img = ImageOps.exif_transpose(img)
    gray = np.array(img.convert("L"))
    if min(gray.shape) < 600:
        warnings.append("low_resolution")
        gray = cv2.resize(gray, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
    p1, p99 = np.percentile(gray, [1, 99])
    if p99 - p1 < 100:
        warnings.append("low_contrast")
        gray = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    if float(np.std(gray.astype(np.int16) - cv2.medianBlur(gray, 3).astype(np.int16))) > 6:
        warnings.append("denoised")
        gray = cv2.medianBlur(gray, 3)
    angle = _skew_angle(gray)
    if angle:
        warnings.append(f"deskewed_{angle:.2f}deg")
        h, w = gray.shape
        m = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1.0)
        gray = cv2.warpAffine(gray, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    return Image.fromarray(gray), warnings


def _skew_angle(gray) -> float:
    """Projection-profile search over -6..6 degrees; returns 0 unless alignment improves by >5%."""
    small = cv2.resize(gray, None, fx=0.5, fy=0.5) if max(gray.shape) > 1500 else gray
    bw = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    h, w = bw.shape
    base, best, best_v = None, 0.0, -1.0
    for a in np.arange(-6.0, 6.01, 0.25):
        m = cv2.getRotationMatrix2D((w / 2, h / 2), float(a), 1.0)
        v = float(np.var(cv2.warpAffine(bw, m, (w, h), flags=cv2.INTER_NEAREST).sum(axis=1, dtype=np.float64)))
        if abs(a) < 1e-9:
            base = v
        if v > best_v:
            best_v, best = v, float(a)
    return best if base and best_v > base * 1.05 and abs(best) >= 0.5 else 0.0


def ocr_image(img: Image.Image):
    """Return (text, mean_confidence_0_1 or None, warnings)."""
    prepped, warnings = preprocess(img)
    try:
        osd = pytesseract.image_to_osd(prepped, config="--psm 0", timeout=settings.OCR_TIMEOUT, output_type=pytesseract.Output.DICT)
        rot = int(osd.get("rotate", 0))
        if rot and float(osd.get("orientation_conf", 0)) > 2:
            prepped = prepped.rotate(-rot, expand=True, fillcolor=255)
            warnings.append(f"rotated_{rot}")
    except Exception:  # OSD fails on sparse pages; not fatal
        pass
    try:
        data = pytesseract.image_to_data(prepped, lang=settings.OCR_LANG, config="--psm 6", timeout=settings.OCR_TIMEOUT, output_type=pytesseract.Output.DICT)
    except pytesseract.TesseractError:  # a configured language pack is missing: fall back to English
        warnings.append("ocr_language_fallback")
        data = pytesseract.image_to_data(prepped, lang="eng", config="--psm 6", timeout=settings.OCR_TIMEOUT, output_type=pytesseract.Output.DICT)
    lines, confs = {}, []
    for i, word in enumerate(data["text"]):
        word = word.strip()
        conf = float(data["conf"][i])
        if not word or conf < 0:
            continue
        key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
        lines.setdefault(key, []).append(word)
        confs.append(conf)
    text = "\n".join(" ".join(v) for _, v in sorted(lines.items()))
    conf = (sum(confs) / len(confs) / 100.0) if confs else None
    if conf is not None and conf < 0.6:
        warnings.append("low_ocr_confidence")
    if not text.strip():
        warnings.append("no_text_detected")
    return text, conf, warnings

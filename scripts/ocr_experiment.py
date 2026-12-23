"""Compare OCR preprocessing variants on the degraded fixtures (run inside the backend container)."""
import sys, re
import cv2, numpy as np, pytesseract
from PIL import Image, ImageOps
EXPECT = ["INV-0042", "15.00", "60.00", "5.00", "40.00", "100.00", "10.00", "110.00", "Acme", "2026-03-15"]

def skew_profile(gray):
    small = cv2.resize(gray, None, fx=0.5, fy=0.5) if max(gray.shape) > 1500 else gray
    bw = cv2.threshold(small, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    h, w = bw.shape; best, best_v, base = 0.0, -1, None
    for a in np.arange(-6, 6.01, 0.25):
        m = cv2.getRotationMatrix2D((w/2, h/2), a, 1.0)
        r = cv2.warpAffine(bw, m, (w, h), flags=cv2.INTER_NEAREST)
        v = np.var(r.sum(axis=1, dtype=np.float64))
        if a == 0: base = v
        if v > best_v: best_v, best = v, a
    return best if base and best_v > base * 1.05 else 0.0

def variants(img):
    g = np.array(ImageOps.exif_transpose(img).convert("L"))
    yield "raw_gray", g
    yield "clahe", cv2.createCLAHE(2.0, (8, 8)).apply(g)
    a = skew_profile(g)
    def rot(x):
        h, w = x.shape; m = cv2.getRotationMatrix2D((w/2, h/2), a, 1.0)
        return cv2.warpAffine(x, m, (w, h), flags=cv2.INTER_CUBIC, borderMode=cv2.BORDER_REPLICATE)
    yield f"deskew({a})", rot(g)
    yield f"deskew+denoise", rot(cv2.fastNlMeansDenoising(g, None, h=7))
    yield f"deskew+median3", rot(cv2.medianBlur(g, 3))
    yield f"deskew+median3+up1.5", cv2.resize(rot(cv2.medianBlur(g, 3)), None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)

for path in sys.argv[1:]:
    print("##", path)
    img = Image.open(path)
    for name, arr in variants(img):
        for psm in (6, 4):
            d = pytesseract.image_to_data(Image.fromarray(arr), config=f"--psm {psm}", output_type=pytesseract.Output.DICT)
            words = [w for w, c in zip(d["text"], d["conf"]) if w.strip() and float(c) >= 0]
            text = " ".join(words)
            hit = sum(1 for e in EXPECT if e.lower() in text.lower())
            print(f"  {name:24} psm{psm}: {hit}/{len(EXPECT)} expected tokens")

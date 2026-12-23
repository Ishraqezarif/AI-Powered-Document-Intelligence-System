"""Large-document benchmark. Runs INSIDE the backend container:

    docker compose cp scripts/benchmark.py backend:/tmp/benchmark.py
    docker compose exec backend python /tmp/benchmark.py --pages 1000 --scanned 20

The worker must run with EXTRACTION_MODE=skip (docker-compose.bench.yml): this measures
reading / OCR / segmentation / indexing throughput and memory, NOT extraction accuracy.
"""
import argparse, io, json, os, sys, time
import httpx
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen import canvas

BASE = os.environ.get("BENCH_BASE", "http://localhost:8000/api/v1")


def build_pdf(path, pages, scanned_every):
    c = canvas.Canvas(path, pagesize=A4)
    font = ImageFont.load_default()
    n_scanned = 0
    for i in range(1, pages + 1):
        if scanned_every and i % scanned_every == 0:
            im = Image.new("L", (1240, 1754), 255)
            d = ImageDraw.Draw(im)
            for k in range(14):
                d.text((100, 120 + k * 60), f"Scanned page {i} line {k} ledger entry {i * 7 + k}.00", fill=0, font=font)
            buf = io.BytesIO(); im.save(buf, "PNG"); buf.seek(0)
            from reportlab.lib.utils import ImageReader
            c.drawImage(ImageReader(buf), 0, 0, width=A4[0], height=A4[1])
            n_scanned += 1
        else:
            c.setFont("Helvetica", 10)
            c.drawString(60, 800, f"Benchmark ledger page {i}")
            for k in range(40):
                c.drawString(60, 770 - k * 16, f"Entry {i}-{k}  Vendor {k % 9}  amount {(i * 13 + k) % 997}.{k % 100:02d} USD")
        c.showPage()
    c.save()
    return n_scanned


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=1000)
    ap.add_argument("--scanned", type=int, default=0, help="every Nth page is an image page (0=none)")
    ap.add_argument("--out", default="/tmp/bench.json")
    a = ap.parse_args()
    path = "/tmp/bench.pdf"
    t = time.time()
    n_scanned = build_pdf(path, a.pages, a.scanned)
    size = os.path.getsize(path)
    print(f"generated {a.pages} pages ({n_scanned} image pages) {size/1e6:.1f} MB in {time.time()-t:.1f}s", flush=True)
    cl = httpx.Client(base_url=BASE, timeout=120)
    cl.get("/auth/me")
    tok = cl.cookies.get("csrftoken")
    r = cl.post("/auth/login", json={"username": "demo", "password": "demo12345"}, headers={"X-CSRFToken": tok})
    r.raise_for_status()
    tok = cl.cookies.get("csrftoken") or tok
    t0 = time.time()
    with open(path, "rb") as f:
        r = cl.post("/documents", files={"files": ("bench.pdf", f, "application/pdf")}, headers={"X-CSRFToken": tok})
    r.raise_for_status()
    b = r.json()
    print("upload ok", json.dumps(b)[:300], flush=True)
    doc_id = b["files"][0]["document_id"]
    samples, last = [], None
    while True:
        d = cl.get(f"/documents/{doc_id}/status").json()
        el = time.time() - t0
        key = (d.get("status"), d.get("stage"), d.get("completed_units"))
        if key != last:
            samples.append({"t": round(el, 1), "status": d.get("status"), "stage": d.get("stage"), "done": d.get("completed_units"), "total": d.get("total_units")})
            print(samples[-1], flush=True)
            last = key
        if d.get("status") in ("done", "failed", "partial", "needs_review", "completed"):
            break
        time.sleep(2)
        if el > 3600:
            break
    res = {"pages_requested": a.pages, "image_pages": n_scanned, "pdf_bytes": size, "elapsed_s": round(time.time() - t0, 1),
           "final": {k: d.get(k) for k in ("status", "stage", "total_units", "completed_units", "failed_units", "warnings", "failure_reason", "started_at", "finished_at")}, "timeline": samples}
    json.dump(res, open(a.out, "w"), indent=1)
    print(json.dumps(res["final"]), "elapsed", res["elapsed_s"])


main()

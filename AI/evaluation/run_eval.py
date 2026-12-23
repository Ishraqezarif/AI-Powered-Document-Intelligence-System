"""Runs the labelled evaluation set through the live pipeline and writes raw measurements + a report.

Run inside the backend container (stack up, worker in normal LLM mode):
    docker compose cp AI/evaluation backend:/tmp/ev2
    docker compose exec backend python /tmp/ev2/run_eval.py --hardware "<text>"
    docker compose cp backend:/tmp/eval-results AI/evaluation/results

Normalisation used for scoring (documented, applied to both sides): strings casefolded with whitespace collapsed;
amounts compared as Decimal; dates as ISO strings; currency upper-case; invoice numbers compared as exact strings
(leading zeros matter). A label of null means "the document does not state it": any non-null prediction is counted as
an invented value.
"""
import argparse, json, os, re, statistics, sys, time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
import httpx

BASE = os.environ.get("EVAL_BASE", "http://localhost:8000/api/v1")
FIELDS = ["invoice_number", "invoice_date", "supplier_name", "customer_name", "subtotal", "tax", "total", "currency"]
AMOUNTS = {"subtotal", "tax", "total"}
TERMINAL = {"completed", "partial", "failed", "rejected"}


def norm(field, v):
    if v is None or v == "":
        return None
    if field in AMOUNTS:
        try: return Decimal(str(v)).quantize(Decimal("0.01"))
        except InvalidOperation: return str(v)
    if field == "currency": return str(v).upper().strip()
    if field in ("invoice_number", "invoice_date"): return str(v).strip()
    return re.sub(r"\s+", " ", str(v)).strip().casefold()


def dec(v):
    try: return Decimal(str(v)).quantize(Decimal("0.01"))
    except Exception: return None


def item_key(it):
    return (re.sub(r"\s+", " ", str(it.get("description") or "")).strip().casefold(), dec(it.get("amount")))


def parse_ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")) if s else None


def pct(xs, p):
    xs = sorted(xs)
    if not xs: return None
    k = (len(xs) - 1) * p; f = int(k); c = min(f + 1, len(xs) - 1)
    return xs[f] + (xs[c] - xs[f]) * (k - f)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(Path(__file__).parent / "dataset"))
    ap.add_argument("--hardware", default="unspecified")
    ap.add_argument("--timeout", type=int, default=2400)
    a = ap.parse_args()
    data = Path(a.data); meta = json.loads((data / "labels.json").read_text())
    labels, kind = meta["labels"], meta["kind"]
    cl = httpx.Client(base_url=BASE, timeout=120)
    cl.get("/auth/me"); tok = cl.cookies.get("csrftoken")
    cl.post("/auth/login", json={"username": "demo", "password": "demo12345"}, headers={"X-CSRFToken": tok}).raise_for_status()
    tok = cl.cookies.get("csrftoken") or tok
    health = cl.get("/ready").json() if cl.get("/ready").status_code == 200 else {}

    names = sorted(kind)
    handles = [(n, open(data / "files" / n, "rb")) for n in names]
    t_submit = time.time()
    r = cl.post("/documents", files=[("files", (n, h)) for n, h in handles], headers={"X-CSRFToken": tok})
    r.raise_for_status(); up = r.json()
    for _, h in handles: h.close()
    byname = {f["filename"]: f for f in up["files"]}
    print(f"uploaded {len(names)} files: accepted {up['accepted']} rejected {up['rejected']}", flush=True)

    pending = {n: f["document_id"] for n, f in byname.items() if f["accepted"]}
    docs = {}
    while pending and time.time() - t_submit < a.timeout:
        for n, did in list(pending.items()):
            d = cl.get(f"/documents/{did}/status").json()
            if d["status"] in TERMINAL:
                docs[n] = d; del pending[n]
        if pending:
            print(f"  waiting for {len(pending)} document(s) ...", flush=True); time.sleep(5)
    wall = time.time() - t_submit

    rows, field_hits, field_n, invented, inv_n = [], {f: 0 for f in FIELDS}, {f: 0 for f in FIELDS}, [], 0
    li_tp = li_pred = li_gold = 0
    rec_gold = rec_found = rec_extra = 0
    checks = []
    models, prompts = set(), set()
    for n in names:
        if kind[n] == "invalid":
            f = byname[n]
            checks.append({"file": n, "expectation": "rejected or failed with a reason",
                           "observed": "rejected: " + str(f.get("reason")) if not f["accepted"] else docs.get(n, {}).get("status", "no result") + ": " + str(docs.get(n, {}).get("failure_reason")),
                           "pass": (not f["accepted"]) or docs.get(n, {}).get("status") in ("failed", "rejected")})
            continue
        if n not in docs:
            rows.append({"file": n, "kind": kind[n], "status": "timeout"}); continue
        d = docs[n]
        row = {"file": n, "kind": kind[n], "status": d["status"], "warnings": d["warnings"], "failure_reason": d["failure_reason"],
               "queue_to_finish_s": (parse_ts(d["finished_at"]) - parse_ts(d["created_at"])).total_seconds() if d["finished_at"] else None,
               "processing_s": (parse_ts(d["finished_at"]) - parse_ts(d["started_at"])).total_seconds() if d["finished_at"] and d["started_at"] else None,
               "pages_or_sheets": d["total_units"]}
        res = cl.get(f"/documents/{d['id']}/results").json()
        recs = res["records"]
        row["records"] = len(recs)
        for rc in recs: models.add(rc["model"]); prompts.add(rc["prompt_version"])
        if kind[n] == "exact_duplicate":
            checks.append({"file": n, "expectation": "flagged as exact duplicate of digital_01.pdf", "observed": f"duplicate_of={d['duplicate']}" if False else f"duplicate_of={d['duplicate_of']}",
                           "pass": d["duplicate_of"] == byname["digital_01.pdf"]["document_id"]})
            rows.append(row); continue
        gold = labels[n]
        pred = {norm("invoice_number", r_["invoice_number"]): r_ for r_ in recs}
        rec_gold += len(gold)
        used = set()
        for g in gold:
            key = norm("invoice_number", g["invoice_number"])
            p = pred.get(key)
            if p is None and len(gold) == 1 and len(recs) == 1:
                p = recs[0]  # single record: score fields even when the number itself was misread
            if p is not None: used.add(id(p))
            if p is None:
                continue
            if key in pred: rec_found += 1
            for f in FIELDS:
                gv, pv = norm(f, g.get(f)), norm(f, p.get(f))
                if gv is None:
                    inv_n += 1
                    if pv is not None: invented.append({"file": n, "field": f, "value": str(pv)})
                    continue
                field_n[f] += 1
                if gv == pv: field_hits[f] += 1
                else: row.setdefault("misses", []).append({"field": f, "expected": str(gv), "got": None if pv is None else str(pv)})
            gk = [item_key(i) for i in g["line_items"]]; pk = [item_key(i) for i in p["line_items"]]
            tp = 0; pool = list(pk)
            for k in gk:
                if k in pool: pool.remove(k); tp += 1
            li_tp += tp; li_pred += len(pk); li_gold += len(gk)
        rec_extra += len([r_ for r_ in recs if id(r_) not in used])
        issues = {i["rule_code"] for r_ in recs for i in r_["issues"]}
        row["issue_codes"] = sorted(issues)
        if kind[n] == "bad_arithmetic":
            checks.append({"file": n, "expectation": "total_mismatch issue raised", "observed": sorted(issues), "pass": "total_mismatch" in issues})
        if kind[n] == "missing_value" and n == "missing_1.pdf":
            checks.append({"file": n, "expectation": "tax stays null, total not treated as verified (unverifiable_total)",
                           "observed": sorted(issues), "pass": "unverifiable_total" in issues and all(r_["tax"] in (None, "") for r_ in recs)})
        rows.append(row)

    valid = [r_ for r_ in rows if r_.get("queue_to_finish_s") is not None]
    qt = [r_["queue_to_finish_s"] for r_ in valid]; pt = [r_["processing_s"] for r_ in valid if r_["processing_s"] is not None]
    st = {s: sum(1 for r_ in rows if r_["status"] == s) for s in ("completed", "partial", "failed", "timeout")}
    tot_n = sum(field_n.values()); tot_h = sum(field_hits.values())
    out = {
        "dataset_id": meta["dataset_id"], "seed": meta["seed"], "files_total": len(names), "files_scored": len(rows),
        "run_started_utc": datetime.fromtimestamp(t_submit, timezone.utc).isoformat(), "wall_clock_s_all_documents": round(wall, 1),
        "hardware": a.hardware, "config": health, "models_seen": sorted(models), "prompt_versions_seen": sorted(prompts),
        "llm_max_rpm": os.environ.get("LLM_MAX_RPM"), "worker_concurrency": os.environ.get("WORKER_CONCURRENCY"),
        "field_accuracy": {f: {"correct": field_hits[f], "scored": field_n[f]} for f in FIELDS},
        "overall_field_accuracy": {"correct": tot_h, "scored": tot_n},
        "records": {"expected": rec_gold, "found_by_invoice_number": rec_found, "extra_unmatched": rec_extra},
        "line_items": {"gold": li_gold, "predicted": li_pred, "matched": li_tp},
        "null_label_fields": {"checked": inv_n, "invented_values": invented},
        "status_counts": st,
        "timing_s": {"end_to_end_incl_queue": {"mean": statistics.mean(qt) if qt else None, "p95": pct(qt, .95), "max": max(qt) if qt else None},
                     "processing_only": {"mean": statistics.mean(pt) if pt else None, "p95": pct(pt, .95)}},
        "checks": checks, "per_file": rows,
    }
    od = Path(os.environ.get("EVAL_OUT", "/tmp/eval-results")); od.mkdir(parents=True, exist_ok=True)
    (od / f"{meta['dataset_id']}.json").write_text(json.dumps(out, indent=1, default=str))
    print(json.dumps({k: out[k] for k in ("field_accuracy", "overall_field_accuracy", "records", "line_items", "status_counts", "timing_s")}, indent=1, default=str))
    print("invented:", invented); print("checks:", json.dumps(checks, default=str)[:1500])


main()

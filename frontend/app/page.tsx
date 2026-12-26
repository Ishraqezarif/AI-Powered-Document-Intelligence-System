"use client";
import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, isActive, J, qs } from "@/lib/api";

function Progress({ d }: { d: J }) {
  const done = d.completed_units + d.failed_units; const pct = d.total_units ? Math.round((done / d.total_units) * 100) : (d.status === "completed" ? 100 : 0);
  return (
    <div style={{ minWidth: 160 }}>
      <div className="bar" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100} aria-label={`${d.filename} progress`}><i style={{ width: `${pct}%` }} /></div>
      <small className="muted">{d.stage} · {done}/{d.total_units || "?"} units{d.failed_units ? ` · ${d.failed_units} failed` : ""}</small>
    </div>
  );
}

export default function Home() {
  const [over, setOver] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [err, setErr] = useState("");
  const [result, setResult] = useState<J>(null);
  const [batch, setBatch] = useState<J>(null);
  const [docs, setDocs] = useState<J>(null);
  const [f, setF] = useState<Record<string, string>>({});
  const [page, setPage] = useState(1);
  const input = useRef<HTMLInputElement>(null);

  const loadDocs = useCallback(async () => {
    try { setDocs(await api("/documents" + qs({ ...f, page: String(page) }))); } catch (e) { setErr((e as Error).message); }
  }, [f, page]);
  useEffect(() => { loadDocs(); }, [loadDocs]);
  // refresh recovery + polling: the history list is the source of truth, poll while anything is active
  useEffect(() => {
    const active = docs?.results?.some((d: J) => isActive(d.status)) || (batch && !batch.finished);
    if (!active) return;
    const t = setInterval(async () => {
      loadDocs();
      if (batch) try { setBatch(await api(`/batches/${batch.id}`)); } catch { /* ignore */ }
    }, 2000);
    return () => clearInterval(t);
  }, [docs, batch, loadDocs]);
  useEffect(() => { const b = localStorage.getItem("lastBatch"); if (b) api(`/batches/${b}`).then(setBatch).catch(() => localStorage.removeItem("lastBatch")); }, []);

  async function upload(files: FileList | File[]) {
    const list = Array.from(files); if (!list.length) return;
    setUploading(true); setErr(""); setResult(null);
    const fd = new FormData(); list.forEach((x) => fd.append("files", x));
    try {
      const r = await api("/documents", { method: "POST", form: fd });
      setResult(r); localStorage.setItem("lastBatch", r.batch_id);
      setBatch(await api(`/batches/${r.batch_id}`)); loadDocs();
    } catch (e) { setErr((e as Error).message); } finally { setUploading(false); if (input.current) input.current.value = ""; }
  }

  return (
    <>
      <h1>Upload documents</h1>
      {err && <div className="alert err" role="alert">{err}</div>}
      <div className={`drop card ${over ? "over" : ""} ${uploading ? "uploading" : ""}`} onDragOver={(e) => { e.preventDefault(); setOver(true); }} onDragLeave={() => setOver(false)}
        onDrop={(e) => { e.preventDefault(); setOver(false); upload(e.dataTransfer.files); }}>
        <svg className="dz-icon" viewBox="0 0 44 44" fill="none" aria-hidden="true"><path d="M12 6h14l8 8v24H12z" fill="#fff" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" /><path d="M26 6v8h8" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" /><rect x="8" y="24" width="28" height="4" rx="2" fill="#f4dd4f" /></svg>
        <p><strong>Drag and drop files here</strong></p>
        <p className="muted">PDF, JPG, PNG, TIFF, XLSX, XLS or CSV</p>
        <label className="sr" htmlFor="file">Choose files</label>
        <input id="file" className="sr" ref={input} type="file" multiple accept=".pdf,.jpg,.jpeg,.png,.tif,.tiff,.xlsx,.xls,.csv" onChange={(e) => e.target.files && upload(e.target.files)} disabled={uploading} />
        <div className="btn-row"><button type="button" className="secondary" onClick={() => input.current?.click()} disabled={uploading}>Browse files</button></div>
        {uploading && <p role="status">Uploading…</p>}
      </div>

      {result && (
        <div className="card" aria-live="polite">
          <h2>Last upload: {result.accepted} accepted, {result.rejected} rejected</h2>
          <table><thead><tr><th>File</th><th>Outcome</th></tr></thead><tbody>
            {result.files.map((x: J) => (
              <tr key={x.document_id}><td>{x.filename}</td>
                <td>{x.accepted ? <span className="badge ok">accepted</span> : <><span className="badge rejected">rejected</span> <span className="err">{x.reason}</span></>}
                  {x.duplicate_of && <span className="warnmsg"> · identical file already uploaded</span>}</td></tr>
            ))}
          </tbody></table>
        </div>
      )}

      {batch && (
        <div className="card">
          <h2>Batch progress {batch.finished ? <span className="badge completed">finished</span> : <span className="badge processing">running</span>}</h2>
          <table><thead><tr><th>File</th><th>Status</th><th>Progress</th></tr></thead><tbody>
            {batch.documents.map((d: J) => (
              <tr key={d.id}><td><Link href={`/documents/${d.id}`}>{d.filename}</Link></td>
                <td><span className={`badge ${d.status}`}>{d.status}</span>{d.failure_reason && <div className="err">{d.failure_reason}</div>}</td>
                <td><Progress d={d} /></td></tr>
            ))}
          </tbody></table>
        </div>
      )}

      <div className="card">
        <h2>Processing history</h2>
        <form className="row" onSubmit={(e) => { e.preventDefault(); setPage(1); loadDocs(); }} aria-label="Filters">
          {[["filename", "File name"], ["supplier", "Supplier"], ["customer", "Customer"], ["invoice_number", "Invoice no."], ["currency", "Currency"], ["date_from", "Date from"], ["date_to", "Date to"], ["min_amount", "Min total"], ["max_amount", "Max total"]].map(([k, l]) => (
            <label key={k}>{l}<input value={f[k] || ""} type={k.startsWith("date") ? "date" : "text"} onChange={(e) => setF({ ...f, [k]: e.target.value })} style={{ width: k.startsWith("date") ? 140 : 110 }} /></label>
          ))}
          <label>Status<select value={f.status || ""} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">any</option>{["queued", "processing", "completed", "partial", "failed", "rejected"].map((s) => <option key={s}>{s}</option>)}</select></label>
          <label>Review<select value={f.review_status || ""} onChange={(e) => setF({ ...f, review_status: e.target.value })}><option value="">any</option>{["not_required", "pending", "resolved"].map((s) => <option key={s}>{s}</option>)}</select></label>
          <label>Type<select value={f.file_type || ""} onChange={(e) => setF({ ...f, file_type: e.target.value })}><option value="">any</option>{["pdf", "jpg", "png", "tiff", "xlsx", "xls", "csv"].map((s) => <option key={s}>{s}</option>)}</select></label>
          <button>Apply</button>
        </form>
        {!docs ? <p className="muted" role="status">Loading…</p> : docs.results.length === 0 ? <p className="muted">No documents match. Upload files above.</p> : (
          <table style={{ marginTop: 12 }}><thead><tr><th>File</th><th>Type</th><th>Status</th><th>Review</th><th>Progress</th><th>Uploaded</th></tr></thead><tbody>
            {docs.results.map((d: J) => (
              <tr key={d.id}><td><Link href={`/documents/${d.id}`}>{d.filename}</Link></td><td>{d.type || "—"}</td>
                <td><span className={`badge ${d.status}`}>{d.status}</span></td><td><span className={`badge ${d.review_status}`}>{d.review_status.replace("_", " ")}</span></td>
                <td><Progress d={d} /></td><td>{new Date(d.created_at).toLocaleString()}</td></tr>
            ))}
          </tbody></table>
        )}
        {docs && <div className="row" style={{ marginTop: 10 }}>
          <button className="secondary" disabled={!docs.previous} onClick={() => setPage(page - 1)}>Previous</button>
          <span className="muted">Page {page} · {docs.count} documents</span>
          <button className="secondary" disabled={!docs.next} onClick={() => setPage(page + 1)}>Next</button>
        </div>}
      </div>
    </>
  );
}

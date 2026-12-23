"use client";
import Link from "next/link";
import { useState } from "react";
import { api, J, qs } from "@/lib/api";

function Snippet({ text }: { text: string }) {
  // The API marks hits with <b>…</b>; render them as <mark> without injecting raw HTML.
  const parts = String(text || "").split(/(<b>.*?<\/b>)/g);
  return <>{parts.map((p, i) => (p.startsWith("<b>") ? <mark key={i}>{p.replace(/<\/?b>/g, "")}</mark> : <span key={i}>{p.replace(/<[^>]+>/g, "")}</span>))}</>;
}

export default function Search() {
  const [q, setQ] = useState(""); const [mode, setMode] = useState("keyword"); const [f, setF] = useState<Record<string, string>>({});
  const [res, setRes] = useState<J>(null); const [err, setErr] = useState(""); const [busy, setBusy] = useState(false);
  async function run(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr(""); setRes(null);
    try { setRes(await api("/search" + qs({ q, mode, ...f }))); }
    catch (x: J) { setErr(x.message); if (x.status === 503) setRes({ results: [], count: 0 }); }
    finally { setBusy(false); }
  }
  return (
    <>
      <h1>Search documents</h1>
      <form onSubmit={run} className="card">
        <div className="row">
          <label style={{ flex: 1, minWidth: 240 }}>Query<input value={q} onChange={(e) => setQ(e.target.value)} required placeholder="invoice number, supplier, or a description…" /></label>
          <label>Mode<select value={mode} onChange={(e) => setMode(e.target.value)}><option value="keyword">Keyword</option><option value="semantic">Semantic</option><option value="hybrid">Hybrid</option></select></label>
          <button disabled={busy}>{busy ? "Searching…" : "Search"}</button>
        </div>
        <div className="row" style={{ marginTop: 10 }}>
          {[["supplier", "Supplier"], ["customer", "Customer"], ["invoice_number", "Invoice no."], ["currency", "Currency"], ["date_from", "Date from"], ["date_to", "Date to"], ["min_amount", "Min total"], ["max_amount", "Max total"]].map(([k, l]) => (
            <label key={k}>{l}<input type={k.startsWith("date") ? "date" : "text"} value={f[k] || ""} onChange={(e) => setF({ ...f, [k]: e.target.value })} style={{ width: 110 }} /></label>))}
          <label>File type<select value={f.file_type || ""} onChange={(e) => setF({ ...f, file_type: e.target.value })}><option value="">any</option>{["pdf", "jpg", "png", "tiff", "xlsx", "xls", "csv"].map((s) => <option key={s}>{s}</option>)}</select></label>
          <label>Status<select value={f.status || ""} onChange={(e) => setF({ ...f, status: e.target.value })}><option value="">any</option>{["completed", "partial", "failed"].map((s) => <option key={s}>{s}</option>)}</select></label>
          <label>Review<select value={f.review_status || ""} onChange={(e) => setF({ ...f, review_status: e.target.value })}><option value="">any</option>{["not_required", "pending", "resolved"].map((s) => <option key={s}>{s}</option>)}</select></label>
        </div>
      </form>
      {err && <div className="alert err" role="alert">{err}</div>}
      {res?.notes?.length > 0 && <div className="alert warn">{res.notes.join(" ")}</div>}
      {res && <div className="card" aria-live="polite"><h2>{res.count} result{res.count === 1 ? "" : "s"}</h2>
        {res.count === 0 ? <p className="muted">No matching documents.</p> : <table><thead><tr><th>Document</th><th>Match</th><th>Snippet</th><th>Score</th></tr></thead><tbody>
          {res.results.map((r: J) => (
            <tr key={r.document_id}><td><Link href={`/documents/${r.document_id}${r.page ? `?page=${r.page}` : ""}`}>{r.filename}</Link><div><span className={`badge ${r.review_status}`}>{r.review_status.replace("_", " ")}</span></div></td>
              <td>{r.match} <small className="muted">{r.ref}</small></td><td><Snippet text={r.snippet} /></td><td>{Number(r.score).toFixed(3)}</td></tr>))}
        </tbody></table>}
      </div>}
    </>
  );
}

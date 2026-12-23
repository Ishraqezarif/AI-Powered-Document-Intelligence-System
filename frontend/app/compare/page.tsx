"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, J } from "@/lib/api";

export default function Compare() {
  const [docs, setDocs] = useState<J[]>([]); const [list, setList] = useState<J>(null);
  const [l, setL] = useState(""); const [r, setR] = useState(""); const [err, setErr] = useState(""); const [busy, setBusy] = useState(false);
  useEffect(() => {
    api("/documents?page_size=100").then((d) => setDocs(d.results.filter((x: J) => ["completed", "partial"].includes(x.status) && x.type))).catch((e) => setErr(e.message));
    api("/comparisons").then(setList).catch(() => {});
  }, []);
  async function start(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr("");
    try { const c = await api("/comparisons", { method: "POST", body: { left_document: l, right_document: r } }); location.href = `/compare/${c.id}`; }
    catch (x) { setErr((x as Error).message); setBusy(false); }
  }
  const opt = (d: J) => <option key={d.id} value={d.id}>{d.filename} ({d.type})</option>;
  return (
    <>
      <h1>Compare sources</h1>
      {err && <div className="alert err" role="alert">{err}</div>}
      <form className="card row" onSubmit={start}>
        <label>Left source<select value={l} onChange={(e) => setL(e.target.value)} required><option value="">Select…</option>{docs.map(opt)}</select></label>
        <label>Right source<select value={r} onChange={(e) => setR(e.target.value)} required><option value="">Select…</option>{docs.map(opt)}</select></label>
        <button disabled={busy || !l || !r}>{busy ? "Starting…" : "Start comparison"}</button>
        <span className="muted">PDF ↔ PDF or PDF ↔ Excel/CSV. Only your own processed documents are listed.</span>
      </form>
      <div className="card"><h2>Previous comparisons</h2>
        {!list ? <p className="muted">Loading…</p> : list.results.length === 0 ? <p className="muted">None yet.</p> : <table><thead><tr><th>Sources</th><th>Kind</th><th>Status</th><th>Summary</th></tr></thead><tbody>
          {list.results.map((c: J) => (<tr key={c.id}><td><Link href={`/compare/${c.id}`}>{c.left_document.filename} ↔ {c.right_document.filename}</Link></td><td>{c.kind}</td>
            <td><span className={`badge ${c.status}`}>{c.status}</span> {c.stale && <span className="badge stale">stale</span>}</td>
            <td>{Object.entries(c.summary?.counts || {}).map(([k, v]) => `${v} ${k}`).join(", ")}</td></tr>))}</tbody></table>}
      </div>
    </>
  );
}

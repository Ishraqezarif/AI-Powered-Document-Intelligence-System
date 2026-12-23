"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import { api, J } from "@/lib/api";

export default function Review() {
  const [d, setD] = useState<J>(null); const [err, setErr] = useState(""); const [page, setPage] = useState(1);
  useEffect(() => { api(`/review-queue?page=${page}`).then(setD).catch((e) => setErr(e.message)); }, [page]);
  return (
    <>
      <h1>Review queue</h1>
      {err && <div className="alert err" role="alert">{err}</div>}
      {!d ? <p className="muted" role="status">Loading…</p> : d.results.length === 0 ? <div className="card"><p className="ok">Nothing waiting for review.</p></div> : (
        <div className="card"><table><thead><tr><th>Invoice</th><th>Supplier</th><th>Total</th><th>Errors</th><th>Warnings</th><th>Reasons</th></tr></thead><tbody>
          {d.results.map((r: J) => (<tr key={r.record_id}>
            <td><Link href={`/documents/${r.document_id}`}>{r.invoice_number || "(no number)"}</Link><div className="muted">{r.filename}</div></td>
            <td>{r.supplier_name || "—"}</td><td>{r.total ? `${r.total} ${r.currency || ""}` : "—"}</td>
            <td>{r.errors ? <span className="badge error">{r.errors}</span> : 0}</td><td>{r.warnings ? <span className="badge warning">{r.warnings}</span> : 0}</td>
            <td>{r.reasons.join(", ")}</td></tr>))}
        </tbody></table>
          <div className="row" style={{ marginTop: 10 }}><button className="secondary" disabled={!d.previous} onClick={() => setPage(page - 1)}>Previous</button><span className="muted">{d.count} pending</span><button className="secondary" disabled={!d.next} onClick={() => setPage(page + 1)}>Next</button></div>
        </div>)}
    </>
  );
}

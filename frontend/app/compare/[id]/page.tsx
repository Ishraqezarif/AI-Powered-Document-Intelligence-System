"use client";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, J } from "@/lib/api";

export default function ComparisonPage() {
  const { id } = useParams<{ id: string }>();
  const [c, setC] = useState<J>(null); const [err, setErr] = useState(""); const [ver, setVer] = useState<number | null>(null);
  const [rights, setRights] = useState<J[]>([]); const [pick, setPick] = useState<Record<number, string>>({});
  const load = useCallback(async () => {
    try { const d = await api(`/comparisons/${id}${ver ? `?version=${ver}` : ""}`); setC(d); return d; } catch (e) { setErr((e as Error).message); }
  }, [id, ver]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => { if (!c || ["queued", "running"].includes(c.status)) { const t = setInterval(load, 1500); return () => clearInterval(t); } }, [c, load]);
  useEffect(() => { if (c?.right_document?.id) api(`/documents/${c.right_document.id}/results`).then((r) => setRights(r.records)).catch(() => {}); }, [c?.right_document?.id]);

  async function resolve(left: number, right: number | null) {
    setErr("");
    try { await api(`/comparisons/${id}/matches`, { method: "PATCH", body: { pairings: [{ left_record: left, right_record: right }] } }); setVer(null); setTimeout(load, 1500); }
    catch (e) { setErr((e as Error).message); }
  }
  if (!c) return err ? <div className="alert err" role="alert">{err}</div> : <p className="muted" role="status">Loading…</p>;
  const counts = c.summary?.counts || {};
  return (
    <>
      <p><Link href="/compare">← Comparisons</Link></p>
      <h1>{c.left_document.filename} ↔ {c.right_document.filename}</h1>
      {err && <div className="alert err" role="alert">{err}</div>}
      <div className="card row">
        <span className={`badge ${c.status}`}>{c.status}</span>
        {c.stale && <span className="badge stale">stale — data changed since this was computed</span>}
        <span>{c.kind.replace("_", " ↔ ")}</span>
        {Object.entries(counts).map(([k, v]) => <span key={k} className={`badge ${k}`}>{String(v)} {k.replace("_", " ")}</span>)}
        <label>Version<select value={ver ?? c.version} onChange={(e) => setVer(Number(e.target.value))}>{(c.summary?.history || []).map((h: J) => <option key={h.version} value={h.version}>v{h.version} ({new Date(h.computed_at).toLocaleTimeString()})</option>)}</select></label>
        <button onClick={async () => { await api(`/comparisons/${id}/recompute`, { method: "POST" }); setVer(null); setTimeout(load, 1500); }}>Recompute</button>
      </div>
      {c.error && <div className="alert err">{c.error}</div>}
      {c.matches?.length === 0 && c.status === "done" && <p className="muted">No records to compare.</p>}
      {c.matches?.map((m: J) => {
        const L = m.left || {}; const R = m.right || {};
        return (
          <div className="card" key={m.id}>
            <h2><span className={`badge ${m.status}`}>{m.status.replace("_", " ")}</span> {L.invoice_number || R.invoice_number || "(no number)"} {m.manual && <small className="muted">· manual pairing</small>}</h2>
            {R.note && <p className="muted">{R.note}</p>}
            {m.differences.length > 0 && <table><thead><tr><th>Field</th><th>Left ({c.left_document.type})</th><th>Right ({c.right_document.type})</th><th>Result</th><th>Δ</th><th>Sources</th></tr></thead><tbody>
              {m.differences.map((x: J, i: number) => (<tr key={i} className={x.status === "mismatch" || x.status.startsWith("missing") ? "diff-mismatch" : x.status === "unverifiable" ? "diff-unverifiable" : ""}>
                <td>{x.field}{x.item ? ` · ${x.item}` : ""}</td><td>{x.left_raw ?? x.left ?? "—"}</td><td>{x.right_raw ?? x.right ?? "—"}</td>
                <td><span className={`badge ${x.status === "equal" ? "ok" : x.status === "mismatch" ? "mismatched" : x.status}`}>{x.status}</span></td>
                <td>{x.delta ? `${x.delta} ${x.currency || ""}` : ""}</td><td><small>{x.left_ref || "—"} | {x.right_ref || "—"}</small></td></tr>))}
            </tbody></table>}
            {["ambiguous", "missing_right"].includes(m.status) && m.left_record_id && (
              <div className="row" style={{ marginTop: 10 }}>
                <label>Pair with right-side record<select value={pick[m.left_record_id] || ""} onChange={(e) => setPick({ ...pick, [m.left_record_id]: e.target.value })}>
                  <option value="">Select…</option>{rights.map((r) => <option key={r.id} value={r.id}>{r.invoice_number || "(no number)"} · {r.supplier_name || "?"} · {r.total || "?"}{m.candidates.includes(r.id) ? " (candidate)" : ""}</option>)}</select></label>
                <button disabled={!pick[m.left_record_id]} onClick={() => resolve(m.left_record_id, Number(pick[m.left_record_id]))}>Confirm pairing</button>
                <button className="secondary" onClick={() => resolve(m.left_record_id, null)}>No counterpart</button>
              </div>)}
          </div>);
      })}
    </>
  );
}

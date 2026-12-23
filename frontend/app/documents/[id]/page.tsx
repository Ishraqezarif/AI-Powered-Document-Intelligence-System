"use client";
import Link from "next/link";
import { useParams, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { api, isActive, J } from "@/lib/api";

const FIELDS: [string, string][] = [["invoice_number", "Invoice number"], ["invoice_date", "Invoice date (YYYY-MM-DD)"], ["supplier_name", "Supplier"], ["customer_name", "Customer"], ["subtotal", "Subtotal"], ["tax", "Tax"], ["total", "Total"], ["currency", "Currency"]];

function refTarget(ref?: string | null): { page?: number; sheet?: string; cell?: string } {
  if (!ref) return {};
  const p = ref.match(/^p(\d+)/); if (p) return { page: +p[1] };
  const c = ref.match(/^(.+)!([A-Z]+\d+)$/); if (c) return { sheet: c[1], cell: c[2] };
  const r = ref.match(/^(.+)!row(\d+)$/); if (r) return { sheet: r[1], cell: `row${r[2]}` };
  return {};
}

export default function DocumentPage() {
  const { id } = useParams<{ id: string }>();
  const sp = useSearchParams();
  const [res, setRes] = useState<J>(null); const [err, setErr] = useState(""); const [msg, setMsg] = useState("");
  const [ri, setRi] = useState(0);
  const [form, setForm] = useState<J>({}); const [items, setItems] = useState<J[]>([]);
  const [fieldErr, setFieldErr] = useState<J>({});
  const [page, setPage] = useState(Number(sp.get("page")) || 1);
  const [sheet, setSheet] = useState<{ name?: string; rows?: J[]; cell?: string } | null>(null);
  const [hist, setHist] = useState<J>(null);
  const [saving, setSaving] = useState(false);

  const load = useCallback(async () => {
    try { const r = await api(`/documents/${id}/results`); setRes(r); return r; } catch (e) { setErr((e as Error).message); }
  }, [id]);
  useEffect(() => { load(); }, [load]);
  useEffect(() => {
    if (!res || !isActive(res.document.status)) return;
    const t = setInterval(load, 2000); return () => clearInterval(t);
  }, [res, load]);

  const rec = res?.records?.[ri];
  const isSheet = res && ["xlsx", "xls", "csv"].includes(res.document.type);
  useEffect(() => {
    if (!rec) return;
    setForm(Object.fromEntries(FIELDS.map(([k]) => [k, rec[k] ?? ""])));
    setItems(rec.line_items.map((i: J) => ({ description: i.description ?? "", quantity: i.quantity ?? "", unit_price: i.unit_price ?? "", amount: i.amount ?? "" })));
    setFieldErr({});
    api(`/records/${rec.id}/history`).then(setHist).catch(() => setHist(null));
    if (!isSheet && rec.source_pages?.length && !sp.get("page")) setPage(rec.source_pages[0]);
  }, [rec?.id, rec?.version]); // eslint-disable-line react-hooks/exhaustive-deps

  const showSource = useCallback(async (ref?: string | null) => {
    const t = refTarget(ref);
    if (t.page) { setPage(t.page); setSheet(null); }
    if (t.sheet && res) {
      const idx = res.units.find((u: J) => u.label === t.sheet)?.index ?? 1;
      const s = await api(`/documents/${id}/source?sheet=${idx}&limit=2000`);
      setSheet({ name: s.sheet, rows: s.rows, cell: t.cell });
    }
  }, [res, id]);
  useEffect(() => { if (isSheet && res && !sheet && res.units.length) showSource(`${res.units[0].label}!A1`); }, [isSheet, res]); // eslint-disable-line react-hooks/exhaustive-deps

  async function save() {
    if (!rec) return; setSaving(true); setErr(""); setMsg(""); setFieldErr({});
    const changes: J = {};
    FIELDS.forEach(([k]) => { if ((form[k] || "") !== (rec[k] || "")) changes[k] = form[k]; });
    const cur = rec.line_items.map((i: J) => ({ description: i.description ?? "", quantity: i.quantity ?? "", unit_price: i.unit_price ?? "", amount: i.amount ?? "" }));
    if (JSON.stringify(cur) !== JSON.stringify(items)) changes.line_items = items;
    if (!Object.keys(changes).length) { setMsg("No changes to save."); setSaving(false); return; }
    try {
      await api(`/records/${rec.id}`, { method: "PATCH", body: { version: rec.version, changes } });
      setMsg("Saved. Validation re-run; search index and comparisons updated.");
      await load();
    } catch (e: J) {
      if (e.status === 400 && e.details) setFieldErr(e.details); 
      setErr(e.status === 409 ? `${e.message} Your edits are kept below; reload to see the latest.` : e.message);
    } finally { setSaving(false); }
  }
  async function act(path: string, body?: J) { setErr(""); try { await api(path, { method: "POST", body }); await load(); setMsg("Done."); } catch (e) { setErr((e as Error).message); } }

  if (err && !res) return <div className="alert err" role="alert">{err}</div>;
  if (!res) return <p className="muted" role="status">Loading…</p>;
  const d = res.document;
  const issuesFor = (f: string) => (rec?.issues || []).filter((i: J) => i.field === f || i.field.startsWith(f + "["));
  const otherIssues = (rec?.issues || []);
  const pct = d.total_units ? Math.round(((d.completed_units + d.failed_units) / d.total_units) * 100) : 0;

  return (
    <>
      <p><Link href="/">← All documents</Link></p>
      <h1>{d.filename} <span className={`badge ${d.status}`}>{d.status}</span> <span className={`badge ${d.review_status}`}>review: {d.review_status.replace("_", " ")}</span></h1>
      {err && <div className="alert err" role="alert">{err}</div>}
      {msg && <div className="alert ok" role="status">{msg}</div>}
      {isActive(d.status) && <div className="card"><div className="bar" role="progressbar" aria-valuenow={pct}><i style={{ width: `${pct}%` }} /></div><small>{d.stage} · {d.completed_units}/{d.total_units || "?"} units</small></div>}
      {(d.status === "failed" || d.status === "partial") && (
        <div className="alert warn">{d.failure_reason || "Some units failed."}
          {" "}<button className="secondary" onClick={() => act(`/documents/${id}/retry`)}>Retry processing</button></div>)}
      {d.warnings.length > 0 && <div className="alert warn">Warnings: {d.warnings.join(", ")}</div>}
      {res.document_issues.map((i: J) => <div key={i.id} className="alert warn"><span className={`badge ${i.severity}`}>{i.severity}</span> {i.reason}</div>)}

      <div className="split">
        <section className="card preview" aria-label="Source">
          <h2>Source {isSheet ? "" : <small className="muted">page {page}</small>}</h2>
          {!isSheet && ["pdf", "jpg", "png", "tiff"].includes(d.type) && <>
            <div className="row" style={{ marginBottom: 8 }}>
              <button className="secondary" disabled={page <= 1} onClick={() => setPage(page - 1)}>Prev page</button>
              <button className="secondary" disabled={d.total_units ? page >= d.total_units : false} onClick={() => setPage(page + 1)}>Next page</button>
              <a href={`/api/v1/documents/${id}/source`}>Download original</a>
            </div>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            <img src={`/api/v1/documents/${id}/source?page=${page}`} alt={`Page ${page} of ${d.filename}`} />
          </>}
          {isSheet && res.units.length > 0 && <>
            <label>Sheet<select value={sheet?.name || ""} onChange={(e) => showSource(`${e.target.value}!A1`)}>{res.units.map((u: J) => <option key={u.index}>{u.label}</option>)}</select></label>
            {sheet?.rows && <table style={{ marginTop: 8 }}><tbody>
              {sheet.rows.map((r: J) => (<tr key={r.row}><th>{r.row}</th>{Object.entries(r.cells).map(([ref, v]) => <td key={ref} className={sheet.cell === ref || sheet.cell === `row${r.row}` ? "hl" : ""} title={ref}>{String(v)}</td>)}</tr>))}
            </tbody></table>}
          </>}
        </section>

        <section aria-label="Extracted information">
          {res.records.length === 0 ? <div className="card"><p className="muted">{isActive(d.status) ? "Processing…" : "No invoice records were extracted from this document."}</p></div> : <>
            {res.records.length > 1 && <div className="row" style={{ marginBottom: 8 }} role="tablist">{res.records.map((r: J, i: number) => <button key={r.id} role="tab" aria-selected={i === ri} className={i === ri ? "" : "secondary"} onClick={() => { setRi(i); setMsg(""); }}>{r.invoice_number || `Record ${i + 1}`}</button>)}</div>}
            <div className="card">
              <h2>Invoice {rec.invoice_number || "(no number)"} <span className={`badge ${rec.review_status}`}>{rec.review_status.replace("_", " ")}</span> <small className="muted">v{rec.version} · {rec.mode}{rec.model && rec.model !== "none" ? ` · ${rec.model}` : ""}</small></h2>
              {rec.boundary_uncertain && <div className="alert warn">Invoice boundaries are uncertain — confirm the pages belong together.</div>}
              <div className="fieldgrid">
                {FIELDS.map(([k, label]) => {
                  const iss = issuesFor(k); const ev = rec.evidence?.[k];
                  return (<div key={k}>
                    <label>{label}<input value={form[k] ?? ""} onChange={(e) => setForm({ ...form, [k]: e.target.value })} aria-invalid={iss.length > 0 || !!fieldErr[k]} aria-describedby={`m-${k}`} /></label>
                    <div id={`m-${k}`}>
                      {fieldErr[k] && <div className="err">{String(fieldErr[k])}</div>}
                      {iss.map((i: J) => <div key={i.id} className={i.severity === "error" ? "err" : "warnmsg"}>{i.reason}</div>)}
                      {ev?.ref && <small><button type="button" className="secondary" style={{ padding: "0 6px" }} onClick={() => showSource(ev.ref)}>source {ev.ref}</button> <span className="muted">“{String(ev.excerpt || "").slice(0, 40)}”</span></small>}
                      {rec.original_values?.[k] != null && String(rec.original_values[k]) !== String(rec[k] ?? "") && <small className="muted">as printed: {String(rec.original_values[k])}</small>}
                    </div></div>);
                })}
              </div>
              <h2 style={{ marginTop: 16 }}>Line items</h2>
              <table><thead><tr><th>Description</th><th>Qty</th><th>Unit price</th><th>Amount</th><th /></tr></thead><tbody>
                {items.map((it, i) => {
                  const iss = (rec.issues || []).filter((x: J) => x.field.startsWith(`line_items[${i}]`));
                  return (<tr key={i}>{(["description", "quantity", "unit_price", "amount"] as const).map((k) => (
                    <td key={k}><input aria-label={`${k} row ${i + 1}`} value={it[k]} style={{ width: k === "description" ? 180 : 80 }} onChange={(e) => setItems(items.map((x, j) => (j === i ? { ...x, [k]: e.target.value } : x)))} />
                      {fieldErr[`line_items[${i}].${k}`] && <div className="err">{fieldErr[`line_items[${i}].${k}`]}</div>}</td>))}
                    <td>{iss.map((x: J) => <div key={x.id} className="err">{x.reason}</div>)}<button type="button" className="danger" onClick={() => setItems(items.filter((_, j) => j !== i))} aria-label={`Remove row ${i + 1}`}>×</button></td></tr>);
                })}
              </tbody></table>
              <div className="row" style={{ marginTop: 10 }}>
                <button className="secondary" onClick={() => setItems([...items, { description: "", quantity: "", unit_price: "", amount: "" }])}>Add line</button>
                <button onClick={save} disabled={saving}>{saving ? "Saving…" : "Save changes"}</button>
                {rec.review_status === "pending" && <button className="secondary" onClick={() => act(`/records/${rec.id}/review`, { status: "resolved" })}>Mark review resolved</button>}
                {rec.review_status === "resolved" && <button className="secondary" onClick={() => act(`/records/${rec.id}/review`, { status: "pending" })}>Reopen review</button>}
              </div>
            </div>

            <div className="card"><h2>Validation issues ({otherIssues.length})</h2>
              {otherIssues.length === 0 ? <p className="ok">No issues.</p> : otherIssues.map((i: J) => {
                const ref = i.source_refs?.[0] || rec.evidence?.[i.field]?.ref;
                return (<button key={i.id} className="issue" onClick={() => showSource(ref || (rec.source_pages?.[0] ? `p${rec.source_pages[0]}` : ""))}>
                  <span className={`badge ${i.severity}`}>{i.severity}</span> <strong>{i.rule_code}</strong>{i.field && <> · {i.field}</>}<div>{i.reason}</div>
                  {(i.expected || i.observed) && <small className="muted">expected {i.expected || "—"} · observed {i.observed || "—"}{ref ? ` · ${ref}` : ""}</small>}</button>);
              })}
            </div>

            <div className="card"><h2>Audit history</h2>
              {hist && <><p className="muted">Original extraction (immutable): total {hist.original_extraction?.total ?? "null"} · prompt {hist.prompt_version || "n/a"}</p>
                {hist.corrections.length === 0 ? <p className="muted">No corrections yet.</p> : <table><thead><tr><th>When</th><th>Who</th><th>Field</th><th>Old</th><th>New</th></tr></thead><tbody>
                  {hist.corrections.map((c: J) => <tr key={c.id}><td>{new Date(c.at).toLocaleString()}</td><td>{c.actor}</td><td>{c.field}</td><td>{c.old_value ?? "null"}</td><td>{c.new_value ?? "null"}</td></tr>)}</tbody></table>}</>}
            </div>
          </>}
        </section>
      </div>
    </>
  );
}

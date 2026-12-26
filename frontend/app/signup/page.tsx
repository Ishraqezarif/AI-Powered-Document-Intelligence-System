"use client";
import Link from "next/link";
import { useEffect, useMemo, useState } from "react";
import AuthShell from "@/components/AuthShell";
import { api, ApiError } from "@/lib/api";

const joined = (v: unknown) => (Array.isArray(v) ? v.join(" ") : v ? String(v) : "");

function checks(u: string, p: string) {
  return [
    { ok: p.length >= 10, text: "At least 10 characters" },
    { ok: p.length > 0 && !/^\d+$/.test(p), text: "Not only numbers" },
    { ok: p.length > 0 && (!u || !p.toLowerCase().includes(u.toLowerCase())), text: "Doesn't contain your username" },
  ];
}

export default function Signup() {
  const [u, setU] = useState(""); const [p, setP] = useState(""); const [p2, setP2] = useState(""); const [show, setShow] = useState(false);
  const [errs, setErrs] = useState<Record<string, string>>({}); const [top, setTop] = useState(""); const [busy, setBusy] = useState(false);
  const [enabled, setEnabled] = useState(true);
  useEffect(() => { api("/auth/me").then((m) => setEnabled(m.signup_enabled !== false)).catch(() => {}); }, []);
  const rules = useMemo(() => checks(u, p), [u, p]);
  const score = rules.filter((r) => r.ok).length + (p.length >= 14 ? 1 : 0);
  const pct = p ? Math.min(100, Math.round((score / 4) * 100)) : 0;
  const color = pct < 50 ? "var(--err)" : pct < 100 ? "var(--hl)" : "var(--ok)";
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setErrs({}); setTop("");
    if (p !== p2) { setErrs({ confirm: "The passwords don't match." }); return; }
    setBusy(true);
    try { await api("/auth/me"); await api("/auth/register", { method: "POST", body: { username: u, password: p } }); location.href = "/"; }
    catch (x) {
      const d = x instanceof ApiError ? x.details : null;
      if (d && typeof d === "object" && (d.username || d.password)) setErrs({ username: joined(d.username), password: joined(d.password) });
      else setTop((x as Error).message);
      setBusy(false);
    }
  }
  return (
    <AuthShell>
      <div className="auth-card">
        <h1 id="t">Create your account</h1>
        <p className="sub">Your documents stay private to your account.</p>
        {!enabled ? <div className="alert warn" role="alert">Sign up is turned off on this server. Ask the owner for an account.</div> : (
          <form onSubmit={submit} aria-labelledby="t" noValidate>
            {top && <div className="alert err" role="alert">{top}</div>}
            <div>
              <label>Username<input value={u} onChange={(e) => setU(e.target.value)} autoComplete="username" required autoFocus maxLength={64} aria-invalid={!!errs.username} /></label>
              {errs.username ? <div className="field-err" role="alert">{errs.username}</div> : <div className="muted" style={{ fontSize: 12.5, marginTop: 4 }}>3-64 characters. Letters, numbers and . _ - @ + (an email address works).</div>}
            </div>
            <div>
              <div className="pw">
                <label>Password<input type={show ? "text" : "password"} value={p} onChange={(e) => setP(e.target.value)} autoComplete="new-password" required aria-invalid={!!errs.password} /></label>
                <button type="button" className="reveal" onClick={() => setShow(!show)} aria-pressed={show}>{show ? "Hide" : "Show"}</button>
              </div>
              <div className="meter" aria-hidden="true"><i style={{ width: `${pct}%`, background: color }} /></div>
              <ul className="rules" aria-label="Password requirements">{rules.map((r) => <li key={r.text} className={r.ok ? "met" : ""}>{r.text}</li>)}</ul>
              {errs.password && <div className="field-err" role="alert" style={{ marginTop: 6 }}>{errs.password}</div>}
            </div>
            <div>
              <label>Confirm password<input type={show ? "text" : "password"} value={p2} onChange={(e) => setP2(e.target.value)} autoComplete="new-password" required aria-invalid={!!errs.confirm} /></label>
              {(errs.confirm || (p2 && p !== p2)) && <div className="field-err" role="alert">{errs.confirm || "The passwords don't match."}</div>}
            </div>
            <button className="primary" disabled={busy}>{busy ? "Creating account…" : "Create account"}</button>
          </form>
        )}
        <p className="auth-alt">Already have an account? <Link href="/login">Sign in</Link></p>
      </div>
    </AuthShell>
  );
}

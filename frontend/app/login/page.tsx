"use client";
import Link from "next/link";
import { useEffect, useState } from "react";
import AuthShell from "@/components/AuthShell";
import { api } from "@/lib/api";

export default function Login() {
  const [u, setU] = useState(""); const [p, setP] = useState(""); const [show, setShow] = useState(false);
  const [err, setErr] = useState(""); const [busy, setBusy] = useState(false); const [signup, setSignup] = useState(true);
  useEffect(() => { api("/auth/me").then((m) => setSignup(m.signup_enabled !== false)).catch(() => {}); }, []);
  async function submit(e: React.FormEvent) {
    e.preventDefault(); setBusy(true); setErr("");
    try { await api("/auth/me"); await api("/auth/login", { method: "POST", body: { username: u, password: p } }); location.href = "/"; }
    catch (x) { setErr((x as Error).message); setBusy(false); }
  }
  return (
    <AuthShell>
      <div className="auth-card">
        <h1 id="t">Sign in</h1>
        <p className="sub">Welcome back. Pick up where you left off.</p>
        <form onSubmit={submit} aria-labelledby="t">
          {err && <div className="alert err" role="alert">{err}</div>}
          <label>Username<input value={u} onChange={(e) => setU(e.target.value)} autoComplete="username" required autoFocus /></label>
          <div className="pw">
            <label>Password<input type={show ? "text" : "password"} value={p} onChange={(e) => setP(e.target.value)} autoComplete="current-password" required /></label>
            <button type="button" className="reveal" onClick={() => setShow(!show)} aria-pressed={show}>{show ? "Hide" : "Show"}</button>
          </div>
          <button className="primary" disabled={busy}>{busy ? "Signing in…" : "Sign in"}</button>
        </form>
        {signup && <p className="auth-alt">New here? <Link href="/signup">Create an account</Link></p>}
      </div>
    </AuthShell>
  );
}
